"""Step 4a of part 4 (DESIGN.md 90.48): a VRF on a device. Saved answers only; nothing connects."""
from __future__ import annotations

import copy
import pickle
from pathlib import Path

import pytest

from bogolang import device, platforms
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import routes, vrfs
from bogolang.snapshot import VrfError

R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
N1 = Device(name="N1", ip=IP("192.0.2.2"), platform="nxos")
J1 = Device(name="J1", ip=IP("192.0.2.3"), platform="junos")

IOS_BLUE = """\
Routing Table: BLUE
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP

Gateway of last resort is not set

      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks
C        198.51.100.0/24 is directly connected, GigabitEthernet0/0/2.10
L        198.51.100.1/32 is directly connected, GigabitEthernet0/0/2.10
"""
IOS_SHOW_VRF = """\
  Name                             Default RD            Protocols   Interfaces
  BLUE                             64500:1               ipv4        Gi0/0/2.10
  V6                               64500:2               ipv6        Gi0/0/2.20
  __Platform_iVRF:_ID00_           <not set>             ipv4
"""
NXOS_SHOW_VRF = """\
VRF-Name                           VRF-ID State   Reason
BLUE                                    3 Up      --
default                                 1 Up      --
management                              2 Up      --
"""


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    return tmp_path


def _write(folder: Path, d: Device, command: str, text: str) -> None:
    (folder / d.name).mkdir(parents=True, exist_ok=True)
    (folder / d.name / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


def test_a_proved_table_is_read(saved: Path) -> None:
    _write(saved, R1, "show ip route vrf BLUE", IOS_BLUE)
    assert len(routes(R1, vrf="BLUE")) == 2


def test_an_unknown_vrf_is_an_error_not_an_empty_table(saved: Path) -> None:
    _write(saved, R1, "show ip route vrf NOSUCH", "% IP routing table NOSUCH does not exist\n")
    with pytest.raises(VrfError) as e:
        routes(R1, vrf="NOSUCH")
    assert isinstance(e.value, ValueError) and (e.value.device, e.value.vrf) == ("R1", "NOSUCH")
    assert "It said: '% IP routing table NOSUCH does not exist'." in str(e.value)


def test_another_vrf_in_the_answer_is_named(saved: Path) -> None:
    _write(saved, R1, "show ip route vrf RED", IOS_BLUE)
    with pytest.raises(VrfError, match="the answer is the table of 'BLUE'"):
        routes(R1, vrf="RED")


def test_nxos_all_is_refused_before_any_session(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def nothing(*a: object) -> None:
        raise AssertionError("a session was opened")

    monkeypatch.setattr(device, "ssh", nothing)
    monkeypatch.setattr("bogolang.routes.ssh", nothing)
    with pytest.raises(VrfError, match=r"^routes: on nxos \(N1\) the vrf 'all'"):
        routes(N1, vrf="all")
    assert device.record() == []


def test_the_global_table_is_untouched(saved: Path) -> None:
    _write(saved, R1, "show ip route", IOS_BLUE.replace("Routing Table: BLUE\n", ""))
    assert len(routes(R1)) == 2 and len(routes(R1, vrf="")) == 2


def test_vrfs_lists_the_ipv4_vrfs(saved: Path) -> None:
    _write(saved, R1, "show vrf", IOS_SHOW_VRF)
    _write(saved, N1, "show vrf", NXOS_SHOW_VRF)
    assert vrfs(R1) == ["BLUE", "V6"]  # 2026-12-15, DESIGN.md 91.16 1f-1: a VRF with ipv6 alone is listed now
    assert vrfs(N1) == ["BLUE", "management"]


def test_vrfs_refused_drops_the_full_stop(saved: Path) -> None:
    _write(saved, R1, "show vrf", "% Invalid input detected at '^' marker.\n")
    with pytest.raises(ValueError) as e:
        vrfs(R1)
    assert str(e.value) == ("R1 refused 'show vrf': % Invalid input detected at '^' marker. Its vrfs could not be "
                            "listed. On a device with no vrf, call snapshot(d) without vrfs.")


NXOS_BLUE = 'IP Route Table for VRF "BLUE"\n\'*\' denotes best ucast next-hop\n\n'


@pytest.mark.parametrize("d, text", [(R1, IOS_BLUE), (N1, NXOS_BLUE)], ids=["iosxe", "nxos"])
def test_a_name_that_starts_like_another_is_another_vrf(saved: Path, d: Device, text: str) -> None:
    # the names are compared whole, never by their start (4.4; review of 4a, M1)
    _write(saved, d, "show ip route vrf BLUE", text.replace("BLUE", "BLUE2"))
    with pytest.raises(VrfError, match="the answer is the table of 'BLUE2'"):
        routes(d, vrf="BLUE")
    _write(saved, d, "show ip route vrf BLUE2", text)
    with pytest.raises(VrfError, match="the answer is the table of 'BLUE'"):
        routes(d, vrf="BLUE2")


NXOS_BLUE_ROWS = """\
IP Route Table for VRF "BLUE"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

198.51.100.0/24, ubest/mbest: 1/0, attached
    *via 198.51.100.1, Vlan10, [0/0], 3w2d, direct
"""


@pytest.mark.parametrize("d, text, refusal", [(R1, IOS_BLUE, "% Invalid input detected at '^' marker."),
                                              (N1, NXOS_BLUE_ROWS, "% Invalid command at '^' marker.")],
                         ids=["iosxe", "nxos"])
def test_a_refusal_line_beside_a_proof_line_is_judged_by_the_proof(saved: Path, capsys: pytest.CaptureFixture[str],
                                                                    d: Device, text: str, refusal: str) -> None:
    # proof lines, when present, are judged as before: never part a0 (90.48 "Step 4c" 15.1; review of 4c, M11)
    _write(saved, d, "show ip route vrf BLUE", refusal + "\n" + text)
    if d is R1:
        assert len(routes(d, vrf="BLUE")) == 2
    else:  # the proof passes; the nxos layout of the table reader (older than 4c) cannot read past the refusal line
        with pytest.raises(ValueError, match="known layout") as e:
            routes(d, vrf="BLUE")
        assert not isinstance(e.value, VrfError)
    assert f"warning: {d.name} refused 'show ip route vrf BLUE'" in capsys.readouterr().err
    assert not device._RECORD[0].ok
    _write(saved, d, "show ip route vrf RED", refusal + "\n" + text)
    with pytest.raises(VrfError, match="the answer is the table of 'BLUE'"):  # part a', as before
        routes(d, vrf="RED")


def test_a_vrf_error_can_be_pickled_and_copied() -> None:
    # a VrfError raised in a worker process comes back whole (review of 4c, finding 2)
    e = VrfError("R1 has no vrf 'RED'.", "R1", "RED")
    for back in (pickle.loads(pickle.dumps(e)), copy.copy(e)):
        assert type(back) is VrfError
        assert (str(back), back.device, back.vrf) == ("R1 has no vrf 'RED'.", "R1", "RED")


def test_nxos_global_with_no_proof_gets_no_hint(saved: Path) -> None:
    # part b of 4.5 is for ios and iosxe only (review of 4a, M15)
    _write(saved, N1, "show ip route vrf global", "% VRF global not found\n")
    with pytest.raises(VrfError) as e:
        routes(N1, vrf="global")
    assert "routes(d), with no vrf" not in str(e.value)
    _write(saved, R1, "show ip route vrf global", "% IP routing table global does not exist\n")
    with pytest.raises(VrfError, match=r"The global table is read with routes\(d\), with no vrf\."):
        routes(R1, vrf="global")


def test_vrfs_gives_each_name_once(saved: Path) -> None:
    # 5.3 "each once" (review of 4a, M21)
    row = "  BLUE                             64500:1               ipv4        Gi0/0/2.11\n"
    _write(saved, R1, "show vrf", IOS_SHOW_VRF + row)
    assert vrfs(R1) == ["BLUE", "V6"]  # 2026-12-15, DESIGN.md 91.16 1f-1: a VRF with ipv6 alone is listed now


def test_vrfs_refused_never_holds_two_full_stops(saved: Path) -> None:
    # 5.4, DECISION 34: every full stop at the end of the device's words is removed
    _write(saved, R1, "show vrf", "% Invalid input detected..\n")
    with pytest.raises(ValueError) as e:
        vrfs(R1)
    assert str(e.value).startswith("R1 refused 'show vrf': % Invalid input detected. Its vrfs could not be listed.")


NXOS_HEADER = NXOS_SHOW_VRF.splitlines(keepends=True)[0]
NXOS_DEFAULT = "default                                 1 Up      --\n"


def test_vrfs_nxos_with_no_default_row_is_an_error(saved: Path) -> None:
    # 5.4, DECISION 35: nxos always lists default, so an answer without it was cut short
    for text in (NXOS_HEADER, NXOS_SHOW_VRF.replace(NXOS_DEFAULT, "")):
        _write(saved, N1, "show vrf", text)
        with pytest.raises(ValueError) as e:
            vrfs(N1)
        assert str(e.value) == (
            "N1 did not answer 'show vrf' with its whole list of vrfs: the answer holds no row for the vrf "
            "'default', which nxos always lists, so it may have been cut short. It said: 'VRF-Name"
            "                           VRF-ID State   Reason'. Read it again.")
        assert type(e.value) is ValueError
    _write(saved, N1, "show vrf", NXOS_HEADER + NXOS_DEFAULT)
    assert vrfs(N1) == []


STAMPS = ("Load for five secs: 1%/0%; one minute: 1%; five minutes: 1%\n"
          "Time source is NTP, 10:15:22.123 UTC Fri Dec 4 2026\n\n")


def test_exec_timestamps_are_not_an_answer(saved: Path) -> None:
    # DECISION 36: the timestamps the templates skip; a device with no vrf still gives []
    _write(saved, R1, "show vrf", STAMPS)
    assert vrfs(R1) == []
    _write(saved, R1, "show vrf", STAMPS + IOS_SHOW_VRF.splitlines(keepends=True)[0])
    assert vrfs(R1) == []
    _write(saved, R1, "show vrf", STAMPS + IOS_SHOW_VRF)
    assert vrfs(R1) == ["BLUE", "V6"]  # 2026-12-15, DESIGN.md 91.16 1f-1: a VRF with ipv6 alone is listed now
    # the proof is matched line by line, so the timestamps before it change nothing
    _write(saved, R1, "show ip route vrf BLUE", STAMPS + IOS_BLUE)
    assert len(routes(R1, vrf="BLUE")) == 2
    _write(saved, R1, "show ip route vrf RED", STAMPS + "% IP routing table RED does not exist\n")
    with pytest.raises(VrfError, match="no line 'Routing Table: RED'"):
        routes(R1, vrf="RED")


def test_vrfs_on_junos_reads(saved: Path) -> None:  # DESIGN.md 90.48 "Step 4c, 11.", DECISION 59
    _write(saved, J1, "show route instance | display xml",
           (Path(__file__).parent / "junos_real" / "vrf" / "instance.txt").read_text(encoding="utf-8"))
    assert vrfs(J1) == ["BOGO-A", "BOGO-B"]
    assert platforms.has("ios", "vrfs") and platforms.has("junos", "vrfs")


def test_the_save_replay_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    from bogolang import snapshot as snap
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    monkeypatch.setattr(snap, "_SAVED", {})
    snap._saved(R1, "show ip route vrf A", "A")
    snap._saved(R1, "show ip route vrf A", "A")
    assert capsys.readouterr().err == ""
    snap._saved(R1, "show ip route vrf a", "a")
    assert "warning: the saved answer " + str(tmp_path / "R1" / "show_ip_route_vrf_a.txt") in capsys.readouterr().err
