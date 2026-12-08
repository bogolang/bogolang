"""Neighbours and topology, all on saved outputs (replay) through the real ntc-templates. Nothing connects.

The network: a ring R1 - SW1 - SW2 - SW3 - R2 - R1 (two cables between R1 and R2), a spur SW1 - SW4
(SW4's outputs are missing), a spur SW3 - AP-01 (outside the inventory), SW5 alone with CDP and LLDP off.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP, Intf
from bogolang.topology import Link, Topology, neighbors, topology


def cdp(name: str, local: str, remote: str, ip: str = "", platform: str = "cisco C9300-48P") -> str:
    entry = f"  IP address: {ip}\n" if ip else ""
    mgmt = f"Management address(es):\n  IP address: {ip}\n" if ip else "Management address(es):\n"
    return f"""\
-------------------------
Device ID: {name}
Entry address(es):
{entry}Platform: {platform},  Capabilities: Router Switch IGMP
Interface: {local},  Port ID (outgoing port): {remote}
Holdtime : 150 sec

Version :
Cisco IOS Software [Cupertino], Catalyst L3 Switch Software (CAT9K_IOSXE), Version 17.9.4a, RELEASE SOFTWARE (fc3)
Copyright (c) 1986-2023 by Cisco Systems, Inc.

advertisement version: 2
Duplex: full
{mgmt}
"""


def lldp(name: str, local: str, remote: str, ip: str = "") -> str:
    mgmt = f"Management Addresses:\n    IP: {ip}\n" if ip else "Management Addresses - not advertised\n"
    return f"""\
------------------------------------------------
Local Intf: {local}
Chassis id: 00aa.bb00.0201
Port id: {remote}
Port Description: GigabitEthernet{remote[2:]}
System Name: {name}

System Description:
Cisco IOS Software [Amsterdam], ISR Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), Version 17.3.4a, RELEASE SOFTWARE (fc3)
Technical Support: http://www.cisco.com/techsupport
Copyright (c) 1986-2021 by Cisco Systems, Inc.
Compiled Tue 20-Jul-21 02:27 by mcpre

Time remaining: 101 seconds
System Capabilities: B,R
Enabled Capabilities: R
{mgmt}Auto Negotiation - not supported
Physical media capabilities - not advertised
Media Attachment Unit type - not advertised
Vlan ID: - not advertised

"""


def cdp_out(*entries: str) -> str:
    return "".join(entries) + f"\nTotal cdp entries displayed : {len(entries)}\n"


def lldp_out(*entries: str) -> str:
    return "".join(entries) + f"\nTotal entries displayed: {len(entries)}\n"


CDP_OFF = "% CDP is not enabled\n"
LLDP_OFF = "% LLDP is not enabled\n"

OUTPUTS = {
    "R1": (cdp_out(cdp("SW1.example.net", "GigabitEthernet0/0/0", "GigabitEthernet1/0/48", "10.20.30.11"),
                   cdp("R2", "GigabitEthernet0/0/1", "GigabitEthernet0/0/1", platform="cisco ISR4331/K9"),
                   cdp("R2", "GigabitEthernet0/0/2", "GigabitEthernet0/0/2", platform="cisco ISR4331/K9")),
           lldp_out(lldp("R2.example.net", "Gi0/0/1", "Gi0/0/1", "192.0.2.2"),
                    lldp("R2.example.net", "Gi0/0/2", "Gi0/0/2", "192.0.2.2"))),
    "R2": (cdp_out(cdp("R1.example.net", "GigabitEthernet0/0/1", "GigabitEthernet0/0/1", "192.0.2.1"),
                   cdp("R1", "GigabitEthernet0/0/2", "GigabitEthernet0/0/2", "192.0.2.1"),
                   cdp("SW3", "GigabitEthernet0/0/0", "GigabitEthernet1/0/47", "10.20.30.13")),
           LLDP_OFF),
    "SW1": (cdp_out(cdp("R1", "GigabitEthernet1/0/48", "GigabitEthernet0/0/0", "10.20.30.1"),
                    cdp("SW2", "GigabitEthernet1/0/1", "GigabitEthernet1/0/1", "10.20.30.12"),
                    cdp("SW4", "GigabitEthernet1/0/10", "GigabitEthernet1/0/1", "10.20.30.14")),
            lldp_out()),
    "SW2": (cdp_out(cdp("SW1", "GigabitEthernet1/0/1", "GigabitEthernet1/0/1", "10.20.30.11"),
                    cdp("sw3.example.net", "GigabitEthernet1/0/2", "GigabitEthernet1/0/2", "10.20.30.13")),
            lldp_out()),
    "SW3": (CDP_OFF,
            lldp_out(lldp("SW2.example.net", "Gi1/0/2", "Gi1/0/2", "10.20.30.12"),
                     lldp("R2", "Gi1/0/47", "Gi0/0/0"),
                     lldp("AP-01.example.net", "Gi1/0/5", "Gi0", "10.20.30.50"))),
    "SW5": (CDP_OFF, LLDP_OFF),
}
INVENTORY = [Device(name=n, ip=IP(f"10.20.30.{i}"), platform="iosxe" if n == "R1" else "ios")
             for i, n in enumerate(["R1", "R2", "SW1", "SW2", "SW3", "SW4", "SW5"], start=1)]
DEV = {d.name: d for d in INVENTORY}


def _write(folder: Path, name: str, command: str, text: str) -> None:
    (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / name / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    for name, (c, ll) in OUTPUTS.items():  # SW4 has no folder: its outputs are missing
        _write(folder, name, "show cdp neighbors detail", c)
        _write(folder, name, "show lldp neighbors detail", ll)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return folder


# --- neighbors -------------------------------------------------------------------------------

def test_merge_both_protocols(replay: Path) -> None:
    ns = neighbors(DEV["R1"])
    assert [(str(n.local_port), n.name, n.source) for n in ns] == [
        ("Gi0/0/0", "SW1.example.net", "cdp"), ("Gi0/0/1", "R2", "cdp+lldp"), ("Gi0/0/2", "R2", "cdp+lldp")]
    r2 = ns[1]
    assert r2.device == "R1" and r2.local_port == Intf("GigabitEthernet0/0/1")
    assert r2.port == "GigabitEthernet0/0/1"  # CDP preferred
    assert r2.platform == "cisco ISR4331/K9"
    assert r2.ip == IP("192.0.2.2")  # CDP gave none: filled from LLDP
    assert ns[0].ip == IP("10.20.30.11")
    assert [e.command for e in device.record()] == ["show cdp neighbors detail", "show lldp neighbors detail"]


def test_cdp_off_uses_lldp(replay: Path) -> None:
    ns = neighbors(DEV["SW3"])
    assert [(str(n.local_port), n.name, n.port, n.source) for n in ns] == [
        ("Gi1/0/2", "SW2.example.net", "Gi1/0/2", "lldp"), ("Gi1/0/5", "AP-01.example.net", "Gi0", "lldp"),
        ("Gi1/0/47", "R2", "Gi0/0/0", "lldp")]  # sorted by port, not by text
    assert ns[2].ip is None and ns[2].platform == ""


def test_both_off_and_empty(replay: Path) -> None:
    assert neighbors(DEV["SW5"]) == []
    assert len(neighbors(DEV["SW1"])) == 3  # LLDP on, but an empty table


def test_unreadable_output_and_port(replay: Path) -> None:
    _write(replay, "SW5", "show lldp neighbors detail", "this is not an LLDP table\nat all\n")
    _write(replay, "SW5", "show cdp neighbors detail", cdp_out(cdp("X1", "1/0/5", "Gi0/1"), cdp("X2", "Gi1/0/6", "Gi0/2")))
    assert [n.name for n in neighbors(DEV["SW5"])] == ["X2"]


def test_unreadable_answer_is_said_on_one_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 75.2: still no neighbours from it and no error, but one line says so."""
    _write(replay, "SW5", "show lldp neighbors detail", "this is not an LLDP table\nat all\n")
    assert neighbors(DEV["SW5"]) == []  # CDP is off: no word for that one
    assert capsys.readouterr().err == "neighbors(): the LLDP answer of SW5 could not be read. It gives no neighbours.\n"
    assert neighbors(DEV["SW1"]) and capsys.readouterr().err == ""  # an empty table is no fault


def test_topology_fails_a_device_with_no_readable_answer(replay: Path, capsys: pytest.CaptureFixture[str],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    # the CDP layout of ntc-templates reads any text without an error, so the reader is made to refuse
    table = device.Output.table

    def strict(self: device.Output) -> list[device.Row]:
        if self.text.startswith("UNREADABLE"):
            raise ValueError("no layout reads this")
        return table(self)

    monkeypatch.setattr(device.Output, "table", strict)
    bad = "UNREADABLE\n"
    _write(replay, "SW5", "show cdp neighbors detail", bad)
    _write(replay, "SW5", "show lldp neighbors detail", bad)
    _write(replay, "SW3", "show cdp neighbors detail", bad)  # its LLDP answer stays readable
    t = topology(INVENTORY, parallel=3)
    assert ("SW5", "the neighbour answers could not be read") in t.failed
    assert "SW3" not in [n for n, _ in t.failed] and any("SW3" in (k.a, k.b) for k in t.links)
    err = capsys.readouterr().err.splitlines()
    assert sorted(err) == ["neighbors(): the CDP answer of SW3 could not be read. It gives no neighbours.",
                           "neighbors(): the CDP answer of SW5 could not be read. It gives no neighbours.",
                           "neighbors(): the LLDP answer of SW5 could not be read. It gives no neighbours."]


def test_topology_keeps_a_device_whose_other_protocol_is_off(replay: Path) -> None:
    _write(replay, "SW5", "show lldp neighbors detail", "this is not an LLDP table\n")  # and CDP is off
    assert "SW5" not in [n for n, _ in topology(INVENTORY, parallel=3).failed]


def test_platforms(replay: Path) -> None:
    # every platform with CDP or LLDP is named, Junos (LLDP only) too
    with pytest.raises(ValueError, match=r"Supported platforms: ios, iosxe, aireos, nxos, junos\.$"):
        neighbors(Device(name="FW1", ip=IP("10.20.40.1"), platform="asa"))
    with pytest.raises(ValueError, match="netmiko: platform gets sessions"):
        neighbors(Device(name="EOS1", ip=IP("192.0.2.40"), platform="netmiko:arista_eos"))
    with pytest.raises(ValueError, match="'bogus' is not a known platform"):
        neighbors(Device(name="X1", ip=IP("192.0.2.41"), platform="bogus"))
    assert device.record() == []


def test_missing_output_is_an_error(replay: Path) -> None:
    with pytest.raises(RuntimeError, match="no saved output"):
        neighbors(DEV["SW4"])


# --- topology --------------------------------------------------------------------------------

@pytest.fixture
def topo(replay: Path) -> Topology:
    return topology(INVENTORY, parallel=3)


def test_nodes_and_failed(topo: Topology) -> None:
    assert topo.nodes == ["AP-01.example.net", "R1", "R2", "SW1", "SW2", "SW3", "SW4", "SW5"]
    assert [n for n, _ in topo.failed] == ["SW4"] and "no saved output" in topo.failed[0][1]
    assert repr(topo) == "Topology(8 nodes, 8 links, 1 failed)"


def test_links(topo: Topology) -> None:
    assert topo.links == [
        Link("AP-01.example.net", "Gi0", "SW3", "Gi1/0/5"),  # only SW3 sees it
        Link("R1", "Gi0/0/0", "SW1", "Gi1/0/48"),
        Link("R1", "Gi0/0/1", "R2", "Gi0/0/1"),  # two cables, two links
        Link("R1", "Gi0/0/2", "R2", "Gi0/0/2"),
        Link("R2", "Gi0/0/0", "SW3", "Gi1/0/47"),  # CDP on one side, LLDP on the other
        Link("SW1", "Gi1/0/1", "SW2", "Gi1/0/1"),
        Link("SW1", "Gi1/0/10", "SW4", "Gi1/0/1"),  # SW4 failed: kept with what SW1 knows
        Link("SW2", "Gi1/0/2", "SW3", "Gi1/0/2"),
    ]
    assert topo.neighbors_of("R1") == ["R2", "SW1"]
    assert topo.neighbors_of("SW5") == []


def test_path(topo: Topology) -> None:
    assert topo.path("R1", "SW3") == ["R1", "R2", "SW3"]  # the ring's short side
    assert topo.path("SW4", "AP-01.example.net") == ["SW4", "SW1", "SW2", "SW3", "AP-01.example.net"]
    assert topo.path("SW2", "SW2") == ["SW2"]
    assert topo.path("R1", "SW5") == []
    with pytest.raises(ValueError, match="'SW9' is not a node"):
        topo.path("R1", "SW9")


def test_parallel_checked(replay: Path) -> None:
    for bad in (0, -1, True):
        with pytest.raises(ValueError, match="parallel"):
            topology(INVENTORY, parallel=bad)


def test_order_does_not_depend_on_parallel(replay: Path) -> None:
    one, many = topology(INVENTORY, parallel=1), topology(INVENTORY[::-1], parallel=7)
    assert one.links == many.links and one.nodes == many.nodes


def test_run_record(topo: Topology) -> None:
    rec = device.record()
    assert len(rec) == 13  # two commands for each of the six readable devices, one failed for SW4
    assert sorted({e.device for e in rec}) == sorted(DEV)
    sw4 = [e for e in rec if e.device == "SW4"]
    assert len(sw4) == 1 and not sw4[0].ok and sw4[0].command == "show cdp neighbors detail"
    assert all(e.ok for e in rec if e.device != "SW4")


# --- save ------------------------------------------------------------------------------------

def test_save_json(topo: Topology, tmp_path: Path) -> None:
    f = tmp_path / "net.json"
    topo.save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    assert j["nodes"] == topo.nodes and [Link(**k) for k in j["links"]] == topo.links
    assert j["failed"][0]["name"] == "SW4"


def test_save_csv(topo: Topology, tmp_path: Path) -> None:
    f = tmp_path / "net.csv"
    topo.save(str(f))
    with open(f, encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["a", "a_port", "b", "b_port"] and [Link(*r) for r in rows[1:]] == topo.links


def test_save_dot(topo: Topology, tmp_path: Path) -> None:
    f = tmp_path / "net.DOT"
    topo.save(str(f))
    text = f.read_text(encoding="utf-8")
    assert text.startswith("graph topology {") and text.rstrip().endswith("}")
    assert '  "AP-01.example.net" -- "SW3" [taillabel="Gi0", headlabel="Gi1/0/5"];' in text
    assert '  "SW5";' in text and text.count(" -- ") == 8


def test_a_port_named_port_1_is_not_a_port_channel(replay: Path, tmp_path: Path) -> None:
    """DESIGN.md 81.2 point 3: a telephone or an access point that calls its port `Port 1`."""
    _write(replay, "SW5", "show cdp neighbors detail",
           cdp_out(cdp("PHONE-1", "GigabitEthernet1/0/1", "Port 1", platform="Cisco IP Phone 8845")))
    (n,) = neighbors(DEV["SW5"])
    assert n.port == "Port 1"
    topo = topology([DEV["SW5"]])
    assert topo.links == [Link("PHONE-1", "Port 1", "SW5", "Gi1/0/1")]
    topo.save(str(tmp_path / "net.dot"))
    assert '[taillabel="Port 1", headlabel="Gi1/0/1"]' in (tmp_path / "net.dot").read_text(encoding="utf-8")


NXOS_CDP = """\
----------------------------------------
Device ID:sw9.example.net

Interface address(es):
    IPv4 Address: 192.0.2.9
Platform: cisco WS-C3850-48P, Capabilities: Router Switch IGMP Filtering
Interface: mgmt0, Port ID (outgoing port): GigabitEthernet2/3/30
Holdtime: 150 sec

"""


def test_an_answer_that_names_a_neighbour_and_gives_none_is_unreadable(
        replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """DESIGN.md 81.8 point 15: the CDP entry of an NX-OS switch that the template reads with no name."""
    n1 = Device(name="N1", ip=IP("192.0.2.1"), platform="nxos")
    _write(replay, "N1", "show cdp neighbors detail", NXOS_CDP)
    _write(replay, "N1", "show lldp neighbors detail", "                    ^\n% Invalid command at '^' marker.\n")
    assert neighbors(n1) == []
    assert capsys.readouterr().err.splitlines() == [
        "neighbors(): the CDP answer of N1 could not be read. It gives no neighbours.",
        "neighbors(): the LLDP answer of N1 could not be read. It gives no neighbours."]
    assert [e.ok for e in device.record()] == [True, False]  # the refused LLDP read is a failed line


def test_save_unknown(topo: Topology, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\.json, \.csv or \.dot"):
        topo.save(str(tmp_path / "net.png"))
