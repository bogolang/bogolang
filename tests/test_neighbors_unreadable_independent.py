"""A neighbour answer that cannot be read (DESIGN.md 75.2), written from the contract, not the code.

All on saved outputs (replay). Nothing connects. Example names and documentation addresses only.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.topology import neighbors, topology

CDP_CMD = "show cdp neighbors detail"
LLDP_CMD = "show lldp neighbors detail"
CDP_OFF = "% CDP is not enabled\n"
LLDP_OFF = "% LLDP is not enabled\n"
# DESIGN.md 75.2, as made exact after the first run of these tests: the CDP reader never raises, so
# an answer "cannot be read" when it gives no entry and holds a line of refusal or an entry mark.
CDP_BAD = "% Invalid input detected at '^' marker.\n"
CDP_OTHER_FORM = "-----\nDevice ID = SW9 ; port = 3\n"
CDP_PLAIN = "this is not a CDP table\nat all\n"  # nothing certain in it: no neighbours, no word
LLDP_BAD = "this is not an LLDP table\nat all\n"
REASON = "the neighbour answers could not be read"


def cdp_one(name: str, local: str, remote: str) -> str:
    return f"""\
-------------------------
Device ID: {name}
Entry address(es):
  IP address: 192.0.2.50
Platform: cisco C9300-48P,  Capabilities: Router Switch IGMP
Interface: {local},  Port ID (outgoing port): {remote}
Holdtime : 150 sec

Version :
Cisco IOS Software [Cupertino], Catalyst L3 Switch Software (CAT9K_IOSXE), Version 17.9.4a, RELEASE SOFTWARE (fc3)
Copyright (c) 1986-2023 by Cisco Systems, Inc.

advertisement version: 2
Duplex: full
Management address(es):
  IP address: 192.0.2.50

Total cdp entries displayed : 1
"""


def lldp_one(name: str, local: str, remote: str) -> str:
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
Management Addresses:
    IP: 192.0.2.51
Auto Negotiation - not supported
Physical media capabilities - not advertised
Media Attachment Unit type - not advertised
Vlan ID: - not advertised


Total entries displayed: 1
"""


CDP_OK = cdp_one("NB1", "GigabitEthernet1/0/1", "GigabitEthernet1/0/2")
LLDP_OK = lldp_one("NB2", "Gi1/0/3", "Gi1/0/4")

# name: (CDP answer, LLDP answer)
OUTPUTS = {
    "OFF": (CDP_OFF, LLDP_OFF),
    "BAD": (CDP_BAD, LLDP_BAD),
    "CDPONLY": (CDP_OK, LLDP_BAD),
    "LLDPONLY": (CDP_BAD, LLDP_OK),
    "HALFOFF": (CDP_OFF, LLDP_BAD),
    "FORM": (CDP_OTHER_FORM, LLDP_OK),
    "PLAIN": (CDP_PLAIN, LLDP_OK),
}
DEV = {n: Device(name=n, ip=IP(f"192.0.2.{i}"), platform="iosxe" if i % 2 else "ios")
       for i, n in enumerate(OUTPUTS, start=1)}


def _write(folder: Path, name: str, command: str, text: str) -> None:
    (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / name / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "replay"
    for name, (c, ll) in OUTPUTS.items():
        _write(folder, name, CDP_CMD, c)
        _write(folder, name, LLDP_CMD, ll)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def _line(proto: str, name: str) -> str:
    return f"neighbors(): the {proto} answer of {name} could not be read. It gives no neighbours."


def _lines(err: str) -> list[str]:
    return [s.strip() for s in err.splitlines() if s.strip()]


# --- neighbors -------------------------------------------------------------------------------

def test_both_off_no_word(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert neighbors(DEV["OFF"]) == []
    assert capsys.readouterr().err == ""


def test_lldp_unreadable_cdp_readable(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert [n.name for n in neighbors(DEV["CDPONLY"])] == ["NB1"]
    assert _lines(capsys.readouterr().err) == [_line("LLDP", "CDPONLY")]


def test_cdp_unreadable_lldp_readable(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert [n.name for n in neighbors(DEV["LLDPONLY"])] == ["NB2"]
    assert _lines(capsys.readouterr().err) == [_line("CDP", "LLDPONLY")]


def test_entries_in_a_form_not_read_are_unreadable(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert [n.name for n in neighbors(DEV["FORM"])] == ["NB2"]
    assert _lines(capsys.readouterr().err) == [_line("CDP", "FORM")]


def test_text_with_nothing_certain_is_no_neighbours(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert [n.name for n in neighbors(DEV["PLAIN"])] == ["NB2"]
    assert _lines(capsys.readouterr().err) == []


def test_both_unreadable_two_lines_no_exception(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert neighbors(DEV["BAD"]) == []
    assert sorted(_lines(capsys.readouterr().err)) == sorted([_line("CDP", "BAD"), _line("LLDP", "BAD")])


def test_one_off_one_unreadable(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert neighbors(DEV["HALFOFF"]) == []
    assert _lines(capsys.readouterr().err) == [_line("LLDP", "HALFOFF")]


# --- topology --------------------------------------------------------------------------------

def _failed(names: list[str]) -> dict[str, str]:
    topo = topology([DEV[n] for n in names])
    return {n: why for n, why in topo.failed}


def test_topology_both_unreadable_is_failed(replay: Path) -> None:
    failed = _failed(["BAD"])
    assert list(failed) == ["BAD"]
    assert REASON in failed["BAD"], failed


def test_topology_off_is_not_failed(replay: Path) -> None:
    assert _failed(["OFF"]) == {}


def test_topology_one_off_one_unreadable_is_not_failed(replay: Path) -> None:
    # "no answer could be read, and none said the protocol was off": CDP said it was off.
    assert _failed(["HALFOFF"]) == {}


@pytest.mark.parametrize("name, nb", [("CDPONLY", "NB1"), ("LLDPONLY", "NB2")])
def test_topology_one_readable_keeps_its_links(replay: Path, name: str, nb: str) -> None:
    topo = topology([DEV[name]])
    assert name not in [n for n, _ in topo.failed]
    assert any(name in repr(link) and nb in repr(link) for link in topo.links), topo.links


def test_topology_mixed_inventory(replay: Path) -> None:
    topo = topology(list(DEV.values()))
    assert [n for n, _ in topo.failed] == ["BAD"]
    assert REASON in topo.failed[0][1]
