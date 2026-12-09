"""The table of platforms (DESIGN.md 26.6), other makers and the serial console (26.5).

Saved outputs (replay) run through the real ntc-templates. Where a live transport is built,
netmiko's ConnectHandler is a fake. Nothing connects and no serial port is opened.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import keyring
import netmiko
import pytest

from bogolang import device, platforms
from bogolang.acl import acl
from bogolang.audit import __bogo_add_rule__, audit
from bogolang.change import __bogo_change__
from bogolang.confobj import load_config
from bogolang.device import Config, Device, backup, inventory, serial, ssh
from bogolang.net import IP, IfAddr, Intf, Net, VlanSet
from bogolang.optics import optics
from bogolang.routes import routes
from bogolang.secret import Secret
from bogolang.snapshot import compare, snapshot
from bogolang.topology import neighbors, topology
from bogolang.units import Duration

N1 = Device(name="N1", ip=IP("10.20.30.5"), platform="nxos")
WLC = Device(name="WLC1", ip=IP("10.20.30.6"), platform="aireos")
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")
JUN = Device(name="J1", ip=IP("10.20.30.7"), platform="netmiko:juniper_junos")

NXOS_RUN = """\
!Command: show running-config
!Running configuration last done at: Mon Nov 16 02:10:11 2026
!Time: Mon Nov 16 03:00:00 2026

version 9.3(8) Bios:version 05.45
hostname LAB-N1

feature interface-vlan
feature lacp

vlan 1,10,20

interface Vlan10
  no shutdown
  ip address 10.20.30.1/24

interface port-channel10
  description Peer link
  switchport mode trunk
  switchport trunk allowed vlan 10,20

interface Ethernet1/1
  description Uplink to Core
  switchport mode trunk
  switchport trunk allowed vlan 10,20,30-40
  channel-group 10 mode active

interface Ethernet1/49
  no switchport
  ip address 192.0.2.10/24
  no shutdown

interface mgmt0
  vrf member management
  ip address 10.0.0.5/24
line console
"""

NXOS_ROUTE = """\
IP Route Table for VRF "default"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

0.0.0.0/0, ubest/mbest: 1/0
    *via 192.0.2.1, [1/0], 3w2d, static
10.20.30.0/24, ubest/mbest: 1/0, attached
    *via 10.20.30.1, Vlan10, [0/0], 3w2d, direct
10.20.30.1/32, ubest/mbest: 1/0, attached
    *via 10.20.30.1, Vlan10, [0/0], 3w2d, local
10.20.40.0/24, ubest/mbest: 2/0
    *via 10.20.31.2, Eth1/1, [110/41], 2d01h, ospf-1, intra
    *via 10.20.32.2, Eth1/2, [110/41], 2d01h, ospf-1, intra
10.99.0.0/16, ubest/mbest: 1/0
    *via 192.0.2.9, [20/0], 1w0d, bgp-65000, external, tag 65010
"""

NXOS_BRIEF = """\
IP Interface Status for VRF "default"(1)
Interface            IP Address      Interface Status
Vlan10               10.20.30.1      protocol-up/link-up/admin-up
Eth1/49              192.0.2.10      protocol-up/link-up/admin-up
"""

NXOS_CDP = """\
----------------------------------------
Device ID:SW1(FOC12345678)
System Name: SW1

Interface address(es):
    IPv4 Address: 10.20.30.11
Platform: N9K-C93180YC-EX, Capabilities: Router Switch IGMP Filtering Supports-STP-Dispute
Interface: Ethernet1/1, Port ID (outgoing port): Ethernet1/1
Holdtime: 170 sec

Version:
Cisco Nexus Operating System (NX-OS) Software, Version 9.3(8)

Advertisement Version: 2

Native VLAN: 1
Duplex: full

MTU: 1500
Physical Location: lab
Mgmt address(es):
    IPv4 Address: 10.0.0.11
"""

WLC_RUN = """\
config sysname WLC1
config network telnet disable
config network secureweb enable
config interface address management 10.20.30.6 255.255.255.0 10.20.30.254
config wlan create 1 STAFF STAFF
"""

WLC_SUMMARY = """\

 Number of Interfaces.......................... 2

Interface Name                   Port Vlan Id  IP Address      Type    Ap Mgr Guest
-------------------------------- ---- -------- --------------- ------- ------ -----
management                       1    10       10.20.30.6      Static  Yes    No
virtual                          N/A  N/A      192.0.2.1       Static  No     No
"""


def wlc_cdp(name: str, local: str, remote: str, ip: str) -> str:
    return f"""\
----------------------------------
Device ID: {name}
Entry address(es):
    IP address: {ip}
Platform: cisco WS-C3850-24P,  Capabilities: Router Switch IGMP
Interface: {local},  Port ID (outgoing port): {remote}
Holdtime : 150 sec

Version :
Cisco IOS Software [Fuji], Catalyst L3 Switch Software (CAT3K_CAA-UNIVERSALK9-M), Version 16.9.5

"""


ASA_RUN = """\
: Saved
:
: Serial Number: FCH0000X0XX
: Hardware:   FPR-2110
:
ASA Version 9.16(4)
!
hostname LAB-FW1
!
interface GigabitEthernet1/1
 nameif outside
 security-level 0
 ip address 192.0.2.5 255.255.255.0 standby 192.0.2.6
!
interface GigabitEthernet1/1.100
 vlan 100
 nameif dmz
 security-level 50
 ip address 10.20.50.1 255.255.255.0 standby 10.20.50.2
!
interface Management1/1
 management-only
 nameif management
 security-level 100
 ip address 10.0.0.1 255.255.255.0
!
interface Port-channel1
 nameif inside
 security-level 100
 ip address 10.20.40.1 255.255.255.0
!
interface BVI1
 nameif bridge
 security-level 100
 ip address 10.20.60.1 255.255.255.0
!
interface GigabitEthernet1/8
 shutdown
 no nameif
 no security-level
 no ip address
!
access-list OUTSIDE_IN extended permit tcp any host 192.0.2.5 eq https
ssh 10.0.0.0 255.255.255.0 management
"""


def _write(folder: Path, name: str, command: str, text: str) -> None:
    (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / name / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    for cmd, text in (("show running-config", NXOS_RUN), ("show ip route", NXOS_ROUTE),
                      ("show ip interface brief", NXOS_BRIEF), ("show cdp neighbors detail", NXOS_CDP),
                      ("show lldp neighbors detail", "")):
        _write(folder, "N1", cmd, text)
    for cmd, text in (("show run-config commands", WLC_RUN), ("show interface summary", WLC_SUMMARY),
                      ("show cdp neighbors detail", wlc_cdp("SW1.example.net", "1", "GigabitEthernet1/0/5", "10.20.30.11")
                       + wlc_cdp("SW2", "Port - 2", "GigabitEthernet1/0/6", "10.20.30.12"))):
        _write(folder, "WLC1", cmd, text)
    _write(folder, "FW1", "show running-config", ASA_RUN)
    _write(folder, "J1", "show version", "Hostname: J1\nModel: ex2300-24p\nJunos: 21.4R3-S5\n")
    _write(folder, "COM3", "show version", "Cisco IOS XE Software, Version 17.06.05\n")
    _write(folder, "COM3", "show running-config", "hostname LAB-RTR1\n!\nend\n")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def commands() -> list[str]:
    return [e.command for e in device.record()]


# --- the table ---------------------------------------------------------------------------------

def test_table() -> None:
    assert device.PLATFORMS == platforms.NETMIKO
    assert platforms.command(N1, "routes") == "show ip route" and platforms.command(WLC, "routes") is None
    assert platforms.command(FW1, "routes") == "show route" and platforms.command(WLC, "lldp") is None
    assert platforms.command(WLC, "config") == "show run-config commands"
    assert platforms.command(JUN, "config") is None
    assert [p for p in platforms.NETMIKO if platforms.has(p, "change")] == ["ios", "iosxe", "asa", "nxos", "junos"]
    assert [p for p in platforms.NETMIKO if platforms.has(p, "timer")] == ["ios", "iosxe", "junos"]
    with pytest.raises(ValueError, match=r"^routes\(\) does not work on platform 'aireos' \(WLC1\)\. "
                                         r"Supported platforms: ios, iosxe, asa, nxos, junos\.$"):
        platforms.need(WLC, "routes", "routes()")
    with pytest.raises(ValueError, match="'nosuch' is not a known platform.*or netmiko:NAME"):
        platforms.need(Device(name="X", ip=IP("10.20.30.9"), platform="nosuch"), "routes", "routes()")


@pytest.mark.parametrize("call, d, words", [
    (routes, WLC, r"routes\(\) .* 'aireos'"),
    (neighbors, FW1, r"neighbors\(\) .* 'asa'"),
    (optics, N1, r"optics\(\) .* 'nxos'"),
    (backup, JUN, r"backup\(\) .* 'netmiko:juniper_junos'.*gets sessions, show, run and saved outputs only"),
    (snapshot, JUN, r"snapshot\(\) .* 'netmiko:juniper_junos'"),
    (routes, JUN, r"routes\(\) .* 'netmiko:juniper_junos'"),
    (neighbors, JUN, r"neighbors\(\) .* 'netmiko:juniper_junos'"),
])
def test_refused_before_anything_is_read(replay: Path, call: Any, d: Device, words: str) -> None:
    with pytest.raises(ValueError, match=words):
        call(d)
    assert device.record() == []


@pytest.mark.parametrize("d, timer, words", [
    (WLC, None, "A change block does not work on platform 'aireos'"),
    (JUN, None, "A change block does not work on platform 'netmiko:juniper_junos'"),
    (N1, Duration(5, "min"), "revert_after does not work on platform 'nxos'.*Supported platforms: ios, iosxe"),
    (FW1, Duration(5, "min"), "revert_after does not work on platform 'asa'"),
])
def test_change_refused(replay: Path, d: Device, timer: Duration | None, words: str) -> None:
    with pytest.raises(ValueError, match=words):
        __bogo_change__(d, timer)
    assert device.record() == []


@pytest.mark.parametrize("platform, words", [("aireos", "'aireos'")])
def test_acl_later_or_no(tmp_path: Path, platform: str, words: str) -> None:
    p = tmp_path / "x.cfg"
    p.write_text("ip access-list extended EDGE\n permit ip any any\n", encoding="utf-8")
    assert acl(load_config(str(p)), "EDGE").name == "EDGE"  # ios: built
    with pytest.raises(ValueError, match=words + ".*Supported platforms: ios, iosxe"):
        acl(load_config(str(p), platform=platform), "EDGE")


def test_acl_ios_form_on_asa(tmp_path: Path) -> None:  # DESIGN.md 90.53: acl() works on asa
    p = tmp_path / "x.cfg"
    p.write_text("ip access-list extended EDGE\n permit ip any any\n", encoding="utf-8")
    with pytest.raises(ValueError) as e:
        acl(load_config(str(p), platform="asa"), "EDGE")
    assert type(e.value) is ValueError
    assert str(e.value) == ("Access list 'EDGE' is written as on IOS ('ip access-list extended EDGE'), but "
                            "the configuration of x is read as platform 'asa'. An ASA writes its lists as "
                            "'access-list EDGE extended ...'.")


def test_acl_ios_form_on_nxos(tmp_path: Path) -> None:  # DESIGN.md 90.54: acl() works on nxos
    p = tmp_path / "x.cfg"
    p.write_text("ip access-list extended EDGE\n permit ip any any\n", encoding="utf-8")
    with pytest.raises(ValueError) as e:
        acl(load_config(str(p), platform="nxos"), "EDGE")
    assert type(e.value) is ValueError
    assert str(e.value) == ("Access list 'EDGE' is written as on IOS ('ip access-list extended EDGE'), but "
                            "the configuration of x is read as platform 'nxos'. Read it as platform 'ios', "
                            "for example load_config(path, platform=\"ios\").")


# --- NX-OS ---------------------------------------------------------------------------------------

def test_nxos_backup_and_snapshot(replay: Path) -> None:
    assert "hostname LAB-N1" in backup(N1).lines
    s = snapshot(N1)
    assert len(s.routes) == 6 and len(s.interfaces) == 2 and len(s.neighbors) == 1
    assert s.interfaces[0].interface == "Vlan10" and s.neighbors[0].local_interface == "Ethernet1/1"
    assert commands() == ["show running-config", "show ip route", "show cdp neighbors detail",
                          "show ip interface brief", "show running-config"]
    assert not compare(s, s)


def test_nxos_routes(replay: Path) -> None:
    t = routes(N1)
    assert len(t) == 6
    best = t.lookup(IP("10.20.40.9"))
    assert best is not None and best.protocol == "ospf-1 intra" and (best.distance, best.metric) == (110, 41)
    assert [str(r.next_hop) for r in t.lookup_all(IP("10.20.40.9"))] == ["10.20.31.2", "10.20.32.2"]
    assert best.interface == "Eth1/1"
    conn = t.lookup(IP("10.20.30.77"))
    assert conn is not None and conn.next_hop is None and conn.interface == "Vlan10" and conn.protocol == "direct"
    default = t.lookup(IP("203.0.113.1"))
    assert default is not None and (default.net, default.protocol, default.distance) == (Net("0.0.0.0/0"), "static", 1)
    assert str(default.next_hop) == "192.0.2.1" and default.interface == ""
    bgp = t.lookup(IP("10.99.1.1"))
    assert bgp is not None and bgp.protocol == "bgp-65000 external" and bgp.distance == 20
    _write(replay, "N1", "show ip route vrf BLUE", NXOS_ROUTE.replace('"default"', '"BLUE"'))
    assert len(routes(N1, vrf="BLUE")) == 6 and commands()[-1] == "show ip route vrf BLUE"
    assert len(routes(snapshot(N1), vrf="default")) == 6


def test_nxos_neighbors(replay: Path) -> None:
    (n,) = neighbors(N1)
    assert (n.local_port, n.name, n.port) == (Intf("Eth1/1"), "SW1", "Ethernet1/1")


def test_nxos_config_object(replay: Path) -> None:
    cfg = backup(N1)
    assert cfg.hostname == "LAB-N1"
    ifs = {str(i.name): i for i in cfg.interfaces}
    assert list(ifs) == ["Vl10", "Po10", "Eth1/1", "Eth1/49", "Mgmt0"]
    assert ifs["Vl10"].address == IfAddr("10.20.30.1/24") and ifs["Vl10"].mode == "routed"
    assert ifs["Po10"].mode == "trunk" and ifs["Po10"].trunk_vlans == VlanSet("10,20")
    assert ifs["Eth1/1"].description == "Uplink to Core" and ifs["Eth1/1"].trunk_vlans == VlanSet("10,20,30-40")
    assert ifs["Eth1/49"].address == IfAddr("192.0.2.10/24") and ifs["Eth1/49"].mode == "routed"
    assert ifs["Mgmt0"].address == IfAddr("10.0.0.5/24")
    assert ifs["Eth1/1"].lines == ["description Uplink to Core", "switchport mode trunk",
                                   "switchport trunk allowed vlan 10,20,30-40", "channel-group 10 mode active"]
    assert cfg.has("feature lacp") and cfg.section("interface Vlan10")[0].find("ip address") == ["ip address 10.20.30.1/24"]


# --- ASA -----------------------------------------------------------------------------------------

def test_asa_config_object(replay: Path) -> None:
    cfg = backup(FW1)
    assert cfg.hostname == "LAB-FW1"
    ifs = {str(i.name): i for i in cfg.interfaces}
    assert list(ifs) == ["Gi1/1", "Gi1/1.100", "Mgmt1/1", "Po1", "BVI1", "Gi1/8"]
    assert ifs["Gi1/1"].address == IfAddr("192.0.2.5/24") and ifs["Gi1/1"].mode == "routed"
    assert ifs["Gi1/1.100"].address == IfAddr("10.20.50.1/24") and ifs["Gi1/1.100"].has("vlan 100")
    assert ifs["Mgmt1/1"].address == IfAddr("10.0.0.1/24") and ifs["Mgmt1/1"].find("nameif") == ["nameif management"]
    assert ifs["Po1"].address == IfAddr("10.20.40.1/24") and ifs["BVI1"].address == IfAddr("10.20.60.1/24")
    assert ifs["Gi1/8"].address is None and ifs["Gi1/8"].shutdown and ifs["Gi1/8"].mode == ""


# --- AireOS --------------------------------------------------------------------------------------

def test_aireos_backup_and_snapshot(replay: Path) -> None:
    cfg = backup(WLC)
    assert cfg.lines[1] == "config network telnet disable" and commands() == ["show run-config commands"]
    s = snapshot(WLC)
    assert s.routes == [] and len(s.neighbors) == 2
    assert [(r.name, r.ip_address) for r in s.interfaces] == [("management", "10.20.30.6"), ("virtual", "192.0.2.1")]
    assert "show ip route" not in commands() and "config sysname WLC1" in s.config.lines
    assert not compare(s, s)
    later = snapshot(WLC)
    later.interfaces = later.interfaces[:1]
    assert "- virtual 192.0.2.1" in str(compare(s, later))


def test_aireos_backup_drops_the_empty_lines(replay: Path) -> None:
    """DESIGN.md 81.4 point 9. Other platforms keep their answer as it is."""
    answer = "config sysname wlc1\n\nconfig paging disable\n\n"
    device_folder = replay / "WLC1"
    (device_folder / f"{device._slug('show run-config commands')}.txt").write_text(answer, encoding="utf-8")
    cfg = backup(WLC)
    assert cfg.lines == ["config sysname wlc1", "config paging disable"]
    assert Config(Device(name="R1", ip=IP("192.0.2.1")), answer, "").lines == [
        "config sysname wlc1", "", "config paging disable", ""]


def test_aireos_neighbors_and_topology(replay: Path) -> None:
    a, b = neighbors(WLC)
    assert (a.local_port.short, a.name, a.port, str(a.ip)) == ("WlcPort1", "SW1.example.net", "GigabitEthernet1/0/5",
                                                                "10.20.30.11")
    assert b.local_port.short == "WlcPort2" and b.platform == "cisco WS-C3850-24P"
    assert "show lldp neighbors detail" not in commands()
    t = topology([WLC, FW1])
    assert t.links[0] == ("SW1.example.net", "Gi1/0/5", "WLC1", "WlcPort1") and t.nodes[-1] == "WLC1"
    assert t.failed[0][0] == "FW1" and "neighbors() does not work on platform 'asa'" in t.failed[0][1]


def test_aireos_has_no_config_object(replay: Path) -> None:
    cfg = backup(WLC)
    for read in (lambda: cfg.find("config"), lambda: cfg.interfaces, lambda: cfg.hostname):
        with pytest.raises(ValueError, match="The configuration object does not work on platform 'aireos'"):
            read()
    assert cfg.text == WLC_RUN  # the text itself, .save and diff() work


# --- audit -------------------------------------------------------------------------------------

def test_audit_uses_the_platform(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bogolang.audit._RULES", [])

    def ssh_only(d: Device, config: Config, show: Any) -> None:
        if not config.has("ssh "):
            raise AssertionError

    __bogo_add_rule__(ssh_only, "ssh")
    result = audit([FW1, N1, WLC, JUN])
    assert [(r.device, r.passed) for r in result.rows] == [("FW1", True), ("N1", False), ("WLC1", False), ("J1", False)]
    assert "audit() does not work on platform 'aireos'" in result.rows[2].detail
    assert "audit() does not work on platform 'netmiko:juniper_junos'" in result.rows[3].detail
    assert commands() == ["show running-config", "show running-config"]  # the refused devices are not contacted


# --- other makers ------------------------------------------------------------------------------

def test_netmiko_name_in_inventory_and_session(replay: Path, tmp_path: Path) -> None:
    (tmp_path / "d.csv").write_text("name,ip,platform\nJ1,10.20.30.7,netmiko:juniper_junos\n", encoding="utf-8")
    (j1,) = inventory(str(tmp_path / "d.csv"))
    assert j1.platform == "netmiko:juniper_junos" and device._device_type(j1.platform) == "juniper_junos"
    with ssh(j1) as s:
        out = s.show("version")
        assert "Junos: 21.4R3-S5" in out.text and out.lines[0] == "Hostname: J1"
        with pytest.raises(PermissionError):
            s.run("request system reboot")
    rows = out.table()  # the juniper_junos template
    assert rows[0].hostname == "J1" and rows[0].model == "ex2300-24p"


def test_unknown_netmiko_name(replay: Path) -> None:
    with pytest.raises(ValueError, match="'nosuch_box' is not a platform netmiko knows"):
        ssh(Device(name="X", ip=IP("10.20.30.9"), platform="netmiko:nosuch_box"))


# --- the live side, with a fake ConnectHandler -------------------------------------------------

class FakeConn:
    made: list[dict[str, Any]] = []
    last: FakeConn

    def __init__(self, **kw: Any) -> None:
        FakeConn.made.append(kw)
        self.calls: list[Any] = []
        FakeConn.last = self

    def enable(self) -> None:
        self.calls.append("enable")

    def send_command(self, command: str, **kw: Any) -> str:
        self.calls.append(command)
        if kw:  # a line of a change, sent one at a time with the prompt to wait for (DESIGN.md 90.21)
            # the echo of the line, then the prompt, as the package's own wait gives it: the entry needs
            # the top prompt (DESIGN.md 90.26, 90.27), and every line ends at a prompt (90.34)
            return f"{command}\n" + ("R1#" if command == "end" else "R1(config)#")
        return "hostname LAB-RTR1\n!\nend\n" if command == "show running-config" else f"output of {command}\n"

    def send_config_set(self, lines: list[str], **kw: Any) -> str:
        self.calls.append(("config", tuple(lines)))
        return ""

    def read_channel(self) -> str:  # the quiet after the prompt of a line of a change (DESIGN.md 90.33)
        return ""

    def disconnect(self) -> None:
        self.calls.append("disconnect")


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeConn)
    monkeypatch.setattr(FakeConn, "made", [])
    monkeypatch.setattr(keyring, "get_password", lambda service, profile: None)
    clock = {"t": 0.0}  # a false clock for the quiet after each line of a change (DESIGN.md 90.33): no sleep
    monkeypatch.setattr(device, "time", SimpleNamespace(monotonic=lambda: clock["t"],
                                                        sleep=lambda s: clock.update(t=clock["t"] + s)))

    def no_keyboard(*a: object) -> str:
        raise AssertionError("the keyboard was asked")

    monkeypatch.setattr("builtins.input", no_keyboard)
    monkeypatch.setattr("getpass.getpass", no_keyboard)
    return tmp_path


def test_a_show_cut_short_on_aireos_sends_no_cancel_key(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DESIGN.md 90.27 point 3: only the platforms of the line-by-line change are settled after a read
    cut short. On AireOS nothing is written to the channel, and the next command is read as before."""
    from netmiko.exceptions import ReadTimeout

    class Slow(FakeConn):
        def send_command(self, command: str, **kw: Any) -> str:
            if command == "show slow":
                self.calls.append(command)
                raise ReadTimeout("x")
            return super().send_command(command, **kw)

        def write_channel(self, data: str) -> None:
            self.calls.append(("write", data))

        def clear_buffer(self, **kw: Any) -> str:
            self.calls.append("clear")
            return ""

    monkeypatch.setattr(netmiko, "ConnectHandler", Slow)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), None))
    with ssh(Device(name="W1", ip=IP("192.0.2.5"), platform="aireos")) as s:
        with pytest.raises(TimeoutError):
            s.show("slow")
        assert s.show("sysinfo").text == "output of show sysinfo\n"
    assert FakeConn.last.calls == ["show slow", "show sysinfo", "disconnect"]


def test_serial_without_login(live: Path) -> None:
    with serial("COM3", 115200, login="console") as s:
        assert s.device.name == "COM3" and s.device.ip == IP("0.0.0.0") and s.device.platform == "ios"
        assert s.show("version").text == "output of show version\n"
        with pytest.raises(PermissionError):
            s.run("reload")
    assert FakeConn.made == [{"device_type": "cisco_ios_serial", "serial_settings": {"port": "COM3", "baudrate": 115200},
                              "username": "", "password": "", "secret": "", "allow_auto_change": False}]
    assert FakeConn.last.calls == ["show version", "disconnect"]
    assert device._ASKED == {}  # the empty login is not kept for the SSH sessions of the profile


def test_serial_with_stored_login(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stored = {"console": json.dumps({"user": "admin", "password": "pw-in-test", "enable": "en-in-test"})}
    monkeypatch.setattr(keyring, "get_password", lambda service, profile: stored.get(profile))
    with serial("/dev/ttyUSB0", platform="iosxe", login="console") as s:
        assert s.device.name == "ttyUSB0"
    kw = FakeConn.made[0]
    assert kw["serial_settings"] == {"port": "/dev/ttyUSB0", "baudrate": 9600}
    assert (kw["username"], kw["password"], kw["secret"]) == ("admin", "pw-in-test", "en-in-test")
    assert FakeConn.last.calls == ["enable", "disconnect"]


def test_serial_change_and_saved_outputs(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(live / "saved"))
    with serial("COM4") as s:
        with __bogo_change__(s) as c:
            c.section("apply")
            c.line("interface GigabitEthernet1")
            c.section("rollback")
            c.line("default interface GigabitEthernet1")
        calls = FakeConn.last.calls
        i = calls.index("configure terminal")
        assert calls[i:i + 3] == ["configure terminal", "interface GigabitEthernet1", "end"]
    assert (live / "saved" / "COM4" / "show_running_config.txt").is_file()
    assert "[apply] interface GigabitEthernet1" in commands()


def test_serial_replay(replay: Path) -> None:
    with serial("COM3", platform="iosxe") as s:
        assert "17.06.05" in s.show("version").text
        with __bogo_change__(s) as c:  # a replay sends nothing
            c.section("apply")
            c.line("interface GigabitEthernet1")
            c.section("rollback")
            c.line("default interface GigabitEthernet1")
    assert commands() == ["show version", "show running-config", "[apply] interface GigabitEthernet1"]


@pytest.mark.parametrize("platform", ["asa", "nxos", "aireos", "netmiko:juniper_junos"])
def test_serial_platform_without_driver(replay: Path, platform: str) -> None:
    with pytest.raises(ValueError, match=f"no console driver for platform '{platform}'. serial\\(\\) works on: ios, iosxe\\."):
        serial("COM3", platform=platform)


def test_serial_bad_speed(replay: Path) -> None:
    with pytest.raises(ValueError, match="line speed"):
        serial("COM3", 0)


def test_serial_without_pyserial(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "serial", None)
    with pytest.raises(RuntimeError, match="The package pyserial is not installed"):
        serial("COM3")
    assert FakeConn.made == []


def test_netmiko_name_live_and_saved(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(live / "saved"))
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), None))
    with ssh(JUN) as s:
        s.show("version")
    assert FakeConn.made[0]["device_type"] == "juniper_junos" and FakeConn.made[0]["host"] == "10.20.30.7"
    assert (live / "saved" / "J1" / "show_version.txt").read_text(encoding="utf-8") == "output of show version\n"


def _failing(inner: BaseException | None, outer: type[Exception], text: str) -> type[FakeConn]:
    """A ConnectHandler that fails as netmiko does: its own error, raised while handling the real one."""
    class Down(FakeConn):
        def __init__(self, **kw: Any) -> None:
            if inner is None:
                raise outer(text)
            try:
                raise inner
            except BaseException:
                raise outer(text)  # noqa: B904 (netmiko keeps the real error as the context only)
    return Down


SETTINGS = "\n\nDevice settings: cisco_ios 10.20.30.9:22\n"  # the package's words: never shown


@pytest.mark.parametrize("inner, outer, kind, words", [
    (TimeoutError("timed out"), netmiko.NetmikoTimeoutException, TimeoutError, "did not answer: no session after "),
    (None, netmiko.NetmikoAuthenticationException, PermissionError, "refused the login, after "),
    (ConnectionRefusedError(111, "Connection refused"), netmiko.NetmikoTimeoutException, ConnectionError,
     "No session to R9 (10.20.30.9, port 22), after "),
])
def test_session_that_cannot_open(live: Path, monkeypatch: pytest.MonkeyPatch, inner: BaseException | None,
                                  outer: type[Exception], kind: type[Exception], words: str) -> None:
    """DESIGN.md 81.2 point 4: Bogolang's own error and a failed line in the run record."""
    monkeypatch.setattr(netmiko, "ConnectHandler", _failing(inner, outer, "TCP connection failed." + SETTINGS))
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), None))
    with pytest.raises(kind) as e:
        ssh(Device(name="R9", ip=IP("10.20.30.9"), platform="ios"))
    text = str(e.value)
    assert words in text and "R9 (10.20.30.9, port 22)" in text and " seconds" in text
    assert "cisco_ios" not in text and "ops" not in text and "pw-in-test" not in text
    assert e.value.__cause__ is None and e.value.__suppress_context__
    (line,) = device.record()
    assert (line.device, line.command, line.ok, line.error) == ("R9", "ssh", False, text)


def test_jump_host_that_refuses_the_login(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import paramiko  # type: ignore[import-untyped]

    def refused(via: Device, d: Device) -> None:
        raise paramiko.AuthenticationException("Authentication failed.")

    monkeypatch.setattr(device, "_tunnel", refused)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), None))
    with pytest.raises(PermissionError, match=r"^J9 \(192\.0\.2\.9, port 22\) refused the login"):
        ssh(Device(name="R9", ip=IP("10.20.30.9")), via=Device(name="J9", ip=IP("192.0.2.9")))
    assert [(e.device, e.ok) for e in device.record()] == [("R9", False)]
    assert FakeConn.made == []


def test_other_errors_at_opening_are_left_as_they_are(live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netmiko, "ConnectHandler", _failing(None, KeyError, "not about the connection"))
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), None))
    with pytest.raises(KeyError):
        ssh(Device(name="R9", ip=IP("10.20.30.9")))
    assert [e.ok for e in device.record()] == [False]


# --- DESIGN.md 81.5: what the package's own driver writes at login and at the end -------------

REAL_CONNECT = netmiko.ConnectHandler
CONFIG_MODE = {"configure terminal", "conf t", "configure", "config t"}


class FalseDevice:
    """A false device behind the package's channel. No network: it echoes each line, answers the
    few lines a driver waits for, and shows the prompt of its mode, configuration mode included."""

    PROMPTS = {"cisco_ios": ("R1>", "R1#", "R1(config)#"), "cisco_asa": ("FW1>", "FW1#", "FW1(config)#"),
               "cisco_nxos": ("N1#", "N1#", "N1(config)#"),
               "cisco_wlc_ssh": ("(Cisco Controller) >", "(Cisco Controller) >", "(Cisco Controller) config>"),
               "juniper_junos": ("ops@J1> ", "ops@J1> ", "ops@J1# ")}
    ANSWERS = {"show curpriv": "Username : ops\nCurrent privilege level : 1\n",
               "set cli screen-width 511": "Screen width set to 511\n",
               "set cli complete-on-space off": "Disabling complete-on-space\n",
               "set cli screen-length 0": "Screen length set to 0\n",
               "switchport descriptionn x": "                    ^\n% Invalid command at '^' marker.\n"}

    def __init__(self, kind: str) -> None:
        self.kind, self.mode, self.secret_next = kind, 0, False
        self.out, self.part, self.lines = "", "", []  # type: str, str, list[str]
        self.answers = dict(self.ANSWERS)
        # a line in `late` is answered only when the next line comes (a timeout); a line in `stop`
        # makes the next read raise KeyboardInterrupt (Ctrl+C). After either, the device gives what
        # it printed for each line in its own read, as a real device may: chunks
        self.late: set[str] = set()
        self.stop: set[str] = set()
        self.chunks: list[str] | None = None
        self.held, self.interrupt = "", False
        self.place = ""  # `if` after an `interface` line in configuration mode: its prompt shows it (90.42)

    def _prompt(self) -> str:
        p = self.PROMPTS[self.kind][self.mode]
        return p.replace("(config)", f"(config-{self.place})") if self.mode == 2 and self.place else p

    def _put(self, text: str) -> None:
        if self.chunks is None:
            self.out += text
        else:
            self.chunks.append(text)

    def write_channel(self, data: str) -> None:
        if data == "\x03":  # the cancel key (DESIGN.md 90.26): what was held comes, configuration mode is left
            self._line_done()
            self.mode, self.place = min(self.mode, 1), ""
            self._put(f"^C\n{self._prompt()}")
            return
        self.part += data.replace("\r\n", "\n").replace("\r", "\n")
        while "\n" in self.part:
            line, self.part = self.part.split("\n", 1)
            self._line(line)

    def _line_done(self) -> None:
        if self.held:
            self._put(self.held)
            self.held = ""

    def _line(self, line: str) -> None:
        self._line_done()
        if self.secret_next:  # the enable secret: never kept
            self.lines.append("<enable secret>")
            self.secret_next, self.mode = False, 1
            self._put(f"\n{self._prompt()}")
            return
        if line.strip():
            self.lines.append(line.strip())
        word = line.strip().lower()
        if word == "enable" and self.mode == 0 and self.kind in ("cisco_ios", "cisco_asa"):
            self._put(f"{line}\nPassword: ")
            self.secret_next = True
            return
        if word in CONFIG_MODE:
            self.mode, self.place = 2, ""
        elif word == "exit" and self.mode == 2 and self.place:
            self.place = ""
        elif word in ("end", "exit") and self.mode == 2:
            self.mode, self.place = 1, ""
        elif word.startswith("interface ") and self.mode == 2 and self.kind != "cisco_wlc_ssh":
            self.place = "if"
        text = f"{line}\n{self.answers.get(line.strip(), '')}{self._prompt()}"
        if line.strip() in self.late | self.stop:
            self.chunks = [self.out] if self.out else []
            self.out, self.interrupt = "", line.strip() in self.stop
            self.late.discard(line.strip())
            self.stop.discard(line.strip())
            if not self.interrupt:
                self.held = text
                return
        self._put(text)

    def read_channel(self) -> str:
        if self.interrupt:
            self.interrupt = False
            raise KeyboardInterrupt
        if self.chunks is not None:
            return self.chunks.pop(0) if self.chunks else ""
        out, self.out = self.out, ""
        return out

    read_buffer = read_channel


@pytest.fixture
def false_device(live: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, FalseDevice]:
    """The real ConnectHandler and driver classes, with the SSH connection replaced by a FalseDevice."""
    made: dict[str, FalseDevice] = {}

    def establish(self: Any, width: int = 511, height: int = 1000) -> None:
        self.channel = made.setdefault(self.device_type, FalseDevice(self.device_type))

    monkeypatch.setattr(netmiko, "ConnectHandler", REAL_CONNECT)
    monkeypatch.setattr(netmiko.BaseConnection, "establish_connection", establish)
    monkeypatch.setattr(device, "_login", lambda d, ask=True: ("ops", Secret("pw-in-test"), Secret("en-in-test")))
    return made


@pytest.mark.parametrize("platform", sorted(platforms.NETMIKO))
def test_a_session_never_enters_configuration_mode(false_device: dict[str, FalseDevice], platform: str) -> None:
    """DESIGN.md 81.5. The opening Bogolang runs, with the package's own driver, and the end."""
    with ssh(Device(name="X1", ip=IP("192.0.2.1"), platform=platform)):
        pass
    (sim,) = false_device.values()
    print(f"\n{platform}: {sim.lines}")
    assert sim.lines, "nothing was written: the driver was not driven"
    assert not [x for x in sim.lines if x.lower() in CONFIG_MODE]
    assert "en-in-test" not in sim.lines and "pw-in-test" not in sim.lines
    assert device.record() == []  # what the package sends by itself is not a line of the record


def test_nxos_change_with_a_refused_line_rolls_back(false_device: dict[str, FalseDevice]) -> None:
    """DESIGN.md 81.8 point 14: the words of NX-OS stop the change, through the package's own
    driver, one line at a time, and the rollback lines are sent (DESIGN.md 90.21)."""
    from bogolang.change import ChangeError

    with pytest.raises(ChangeError, match=r"refused the apply line `switchport descriptionn x` "
                                          r"\(% Invalid command at '\^' marker\.\)\. 1 of 3 apply lines went in "
                                          r"before it\. The rollback lines were sent") as e:
        with __bogo_change__(Device(name="N1", ip=IP("192.0.2.1"), platform="nxos")) as c:
            c.section("apply")
            c.line("interface fc1/5")
            c.line("switchport descriptionn x")
            c.line("no shutdown")
            c.section("rollback")
            c.line("interface fc1/5")
            c.line("no switchport description")
    assert e.value.rolled_back is True
    sent = false_device["cisco_nxos"].lines
    assert "no shutdown" not in sent  # the first refused line stops the apply lines
    assert sent.index("no switchport description") > sent.index("switchport descriptionn x")
    assert [r.ok for r in device.record() if r.command.startswith("[apply]")] == [True, False, False]


INVALID = "% Invalid input detected at '^' marker."


def _cut_short(false_device: dict[str, FalseDevice], monkeypatch: pytest.MonkeyPatch, how: str) -> FalseDevice:
    """A false IOS device that answers `description slow` late (`late`) or is stopped there by Ctrl+C
    (`stop`), and refuses the rollback line `bad line`. The package waits 1 second, not 120."""
    sim = false_device["cisco_ios"] = FalseDevice("cisco_ios")
    sim.answers["description slow"] = "% a note of the device\n"
    sim.answers["bad line"] = INVALID + "\n"
    getattr(sim, how).add("description slow")
    monkeypatch.setattr(netmiko, "ConnectHandler", lambda **kw: REAL_CONNECT(read_timeout_override=1, **kw))
    return sim


def _change_cut_short() -> None:
    with __bogo_change__(Device(name="R1", ip=IP("192.0.2.1"), platform="ios")) as c:
        c.section("apply")
        c.line("interface Gi1")
        c.line(" description slow")
        c.line(" no shutdown")
        c.section("rollback")
        c.line("interface Gi1")
        c.line(" no description")
        c.line(" bad line")
        c.line(" shutdown")


def test_after_a_timeout_each_line_gets_its_own_answer(false_device: dict[str, FalseDevice],
                                                        monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    """The review of 2026-11-30, F1 and F4. A line whose prompt did not come in time leaves its answer
    in the channel: it must not be read as the answer to `end` or to the rollback lines. The refused
    rollback line is seen on its own line, and the timeout is one sentence."""
    from bogolang.change import ChangeError

    sim = _cut_short(false_device, monkeypatch, "late")
    with pytest.raises(ChangeError) as e:
        _change_cut_short()
    msg = str(e.value)
    assert msg.startswith("The change on R1 failed: the session failed at the apply line `description slow` (the "
                          "device did not give its prompt back within 120 seconds after `description slow`): the device "
                          "may or may not have taken it. 1 of 3 apply lines went in before it. THE ROLLBACK WAS NOT "
                          "COMPLETED (the lines after `bad line` in `interface Gi1` may depend on it): 2 of 4 rollback "
                          f"lines went in; the device refused 1, `bad line` ({INVALID}); 1 was not sent.")  # DESIGN.md 90.42
    assert e.value.rolled_back is False and "Pattern not detected" not in msg
    assert "warning:" not in capsys.readouterr().err
    got = {r.command: (r.ok, r.error, r.said) for r in device.record()}
    assert got["[apply]  description slow"][:2] == (False, "the device did not give its prompt back within "
                                                           "120 seconds after `description slow`")
    assert got["[rollback] interface Gi1"] == (True, "", "")
    assert got["[rollback]  no description"] == (True, "", "")
    assert got["[rollback]  bad line"] == (False, INVALID, "")
    assert "shutdown" not in sim.lines and "no shutdown" not in sim.lines


def test_after_ctrl_c_each_line_gets_its_own_answer(false_device: dict[str, FalseDevice],
                                                    monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """The same after Ctrl+C during a line: the answer the program did not wait for is not the answer
    of the lines after it."""
    sim = _cut_short(false_device, monkeypatch, "stop")
    sim.answers.pop("bad line")
    with pytest.raises(KeyboardInterrupt):
        _change_cut_short()
    err = capsys.readouterr().err
    assert "warning:" not in err and "The rollback lines were sent." in err
    rollback = [(r.command, r.ok, r.error, r.said) for r in device.record() if r.command.startswith("[rollback]")]
    assert rollback == [(f"[rollback] {x}", True, "", "") for x in
                        ("interface Gi1", " no description", " bad line", " shutdown")]
    assert not [r for r in device.record() if r.command == "[apply] end"]


@pytest.mark.parametrize(("printed", "ends"), [
    ("x\nfw1/ctx/admin(config)# ", True),  # an ASA prompt with several slashes
    ("end\nR1#\n*Nov 29 08:00:01.123: %SYS-5-CON", False),  # half a log line: the rest is still to come
    ("end\nR1#\n%SYS-5", False),
    ("end\nR1#\nx%LINK-3-UPDOWN: Interface Gi1, changed state to up", False),  # one rule of a log message
    ("end\nR1#\nWARNING: see %FOO-3-BAR: x", False),
    ("end\nN1#\n2026 Nov 29 08:00:01 N1 %ETHPORT-5-IF_UP: Interface Ethernet1/1 is up", True),
])
def test_where_the_wait_ends_more(printed: str, ends: bool) -> None:
    assert bool(re.search(device.CISCO_PROMPT, printed)) is ends


@pytest.mark.parametrize(("printed", "ends"), [
    ("interface Gi1\nR1(config-if)#", True),
    ("end\nR1#", True),
    ("x\nfw1/ctx(config)# ", True),
    ("end\nR1#\n*Nov 29 08:00:01.123: %SYS-5-CONFIG_I: Configured from console by ops", True),  # a log message after
    ("end\r\nR1#\r\n%LINK-3-UPDOWN: Interface Gi1, changed state to up\r\n", True),
    ("description to R2#", False),  # the echo of a line is not a prompt
    ("interface Gi1\n% Invalid input detected at '^' marker.", False),
    ("R1(config)#\nBuilding configuration...", False),
])
def test_where_the_wait_for_a_line_of_a_change_ends(printed: str, ends: bool) -> None:
    """DESIGN.md 90.21: a line is sent, and the prompt that follows ends the wait. The package looks
    for the pattern with no option, at the end of what the device printed so far."""
    assert bool(re.search(device.CISCO_PROMPT, printed)) is ends


def test_the_false_device_sees_configuration_mode(false_device: dict[str, FalseDevice]) -> None:
    """The proof that the test above can fail: the ASA driver left as the package sets it."""
    from netmiko.cisco.cisco_asa_ssh import CiscoAsaSSH

    CiscoAsaSSH(device_type="cisco_asa", host="192.0.2.1", username="ops", password="x", secret="y").disconnect()
    assert "configure terminal" in false_device["cisco_asa"].lines


def test_a_platform_word_of_an_inventory_system_is_understood() -> None:
    from bogolang import platforms

    assert platforms.from_word("ios") == "ios" and platforms.from_word(" IOSXE ") == "iosxe"
    assert platforms.from_word("cisco_ios") == "ios" and platforms.from_word("cisco_xe") == "iosxe"
    assert platforms.from_word("cisco_asa") == "asa" and platforms.from_word("cisco_nxos") == "nxos"
    assert platforms.from_word("cisco_wlc_ssh") == "aireos"
    assert platforms.from_word("juniper_junos") == "junos"  # DESIGN.md 30.1: the second maker
    assert platforms.from_word("netmiko:hp_procurve") == "netmiko:hp_procurve"
    assert platforms.from_word("something_else") == "" and platforms.from_word("") == ""


class _BlankSpy(FalseDevice):
    """Keeps what is written after `interface Gi1`; a Ctrl+C comes while the answer to the next,
    blank, line is read (DESIGN.md 90.40 point 1)."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.writes: list[str] = []
        self.armed = False

    def write_channel(self, data: str) -> None:
        if self.armed:
            self.writes.append(data)
        super().write_channel(data)

    def _line(self, line: str) -> None:
        if line.strip() == "interface Gi1" and not self.armed:
            self.armed = True
            self.stop.add("")
        super()._line(line)


def _blank_cut_short(false_device: dict[str, FalseDevice]) -> _BlankSpy:
    sim = _BlankSpy("cisco_ios")
    false_device["cisco_ios"] = sim
    with pytest.raises(KeyboardInterrupt):
        with __bogo_change__(Device(name="R1", ip=IP("192.0.2.1"), platform="ios")) as c:
            c.section("apply")
            c.line("interface Gi1\n\n no shutdown")  # a filled template with a blank line
            c.section("rollback")
            c.line("interface Gi1")
            c.line(" shutdown")
    return sim


def test_a_written_blank_line_is_not_recorded_not_sent(false_device: dict[str, FalseDevice]) -> None:
    sim = _blank_cut_short(false_device)
    assert sim.writes[0] == "\n", "the blank line was handed to the package"
    blank = [(r.ok, r.error) for r in device.record() if r.command == "[apply] "]
    assert blank and not blank[0][1].startswith("not sent"), f"a written blank line is recorded {blank}"


def test_a_blank_line_cut_short_is_settled(false_device: dict[str, FalseDevice]) -> None:
    sim = _blank_cut_short(false_device)
    assert sim.writes[0] == "\n"
    assert sim.writes[1] == "\x03", "no cancel key after a blank line cut short"


# --- DESIGN.md 90.42 point 1: the structure of the rollback lines, read alone ---------------------

BGP = ["router bgp 64500", " address-family ipv4", "  network 192.0.2.0 mask 255.255.255.0",
       "  exit-address-family", " address-family ipv6", "  network 2001:db8::/32", "  exit-address-family",
       "no vlan 30"]


def test_shape_levels_parents_under_and_siblings() -> None:
    s = platforms.Shape(BGP)
    assert s.fault == []
    assert s.level == [0, 1, 2, 2, 1, 2, 2, 0]
    assert s.parent == [-1, 0, 1, 1, 0, 4, 4, -1]
    assert [s.under(i) for i in range(8)] == [True, True, False, False, True, False, False, False]
    assert s.sibling(1, 4) and s.sibling(2, 3) and not s.sibling(3, 5) and s.sibling(0, 7)
    assert s.block(0) == [1, 2, 3, 4, 5, 6] and s.block(1) == [2, 3] and s.block(7) == []
    assert s.levels == 3 and s.first(0) and not s.first(1)
    assert s.next == [1, 2, 3, 4, 5, 6, 7, -1]


def test_shape_lines_with_no_command() -> None:
    s = platforms.Shape(["!", "interface Gi1", "", " description a", "  ", " ! a note", "no vlan 30"])
    assert s.command == [False, True, False, True, False, False, True]
    assert s.fault == []
    assert s.next == [1, 3, 3, 6, 6, 6, -1]
    assert s.under(1) and not s.under(3) and s.parent[3] == 1 and s.parent[6] == -1
    assert s.levels == 2


@pytest.mark.parametrize("lines, kind", [
    (["interface Gi1", "\tdescription a"], "tab"),
    (["interface Gi1", " description a", "\t!"], "tab"),  # a line with no command counts too
    (["interface Gi1", " \t", " description a"], "tab"),  # white space only, with a tab
    (["  description a", "interface Gi1"], "parent"),  # no line above it to belong to
    (["interface Gi1", "  description a", " shutdown"], "uneven"),  # 0 / 2 / 1
    (["a", " b", "   c", "  d"], "uneven"),  # 0 / 1 / 3 / 2
])
def test_shape_that_cannot_be_read(lines: list[str], kind: str) -> None:
    assert [k for _, k in platforms.Shape(lines).fault] == [kind]


def test_shape_even_dedents_stay_readable() -> None:
    s = platforms.Shape(["a", "  b", "    c", "  d", "e"])  # 0 / 2 / 4 / 2 / 0
    assert s.fault == [] and s.parent == [-1, 0, 1, 0, -1] and s.levels == 3


def test_shape_first_level_is_the_least_level() -> None:
    s = platforms.Shape(["  a", "   b", "  c"])
    assert s.fault == [] and s.first(0) and s.first(2) and s.parent[1] == 0


def test_openers_by_first_words() -> None:
    assert platforms.opens("interface GigabitEthernet1/0/2") and platforms.opens(" ip access-list extended A")
    assert platforms.opens("Interface Gi1") and platforms.opens("class C1")
    assert not platforms.opens("ip address 192.0.2.1 255.255.255.0") and not platforms.opens("router-id 1.1.1.1")
    assert not platforms.opens("no interface Gi1") and not platforms.opens("")
