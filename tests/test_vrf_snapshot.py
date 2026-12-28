"""Step 4b of part 4 (DESIGN.md 90.48): a VRF in a snapshot. Saved answers only; nothing connects."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Config, Device, Row
from bogolang.net import IP
from bogolang.reach import Moment
from bogolang.routes import routes
from bogolang.snapshot import Snapshot, VrfError, compare, load_snapshot, snapshot

R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
N1 = Device(name="N1", ip=IP("192.0.2.2"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.3"), platform="asa")
T = Moment(datetime(2026, 11, 17, tzinfo=timezone.utc))
GOLDEN = Path(__file__).resolve().parent / "vrf_golden" / "answers"
BLUE = (GOLDEN / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "saved"
    shutil.copytree(GOLDEN, folder)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    return folder


def _write(folder: Path, d: Device, command: str, text: str) -> None:
    (folder / d.name / f"{device._slug(command)}.txt").write_text(text, encoding="utf-8")


def _row(vrf: str, net: str) -> Row:
    return Row({"vrf": vrf, "protocol": "S", "network": net, "prefix_length": "24", "nexthop_ip": "192.0.2.9"})


def _hand(vrf_routes: dict[str, list[Row]] | None = None) -> Snapshot:
    return Snapshot("R1", "iosxe", T, [], [], [], Config(R1, "", ""), vrf_routes)


@pytest.mark.parametrize("d, names, kind, text", [
    (R1, "BLUE", TypeError, 'snapshot: vrfs takes a list of vrf names, such as vrfs=["BLUE"], not str.'),
    (R1, None, TypeError, 'snapshot: vrfs takes a list of vrf names, such as vrfs=["BLUE"], not NoneType.'),
    (R1, ["A B", 1], TypeError, "snapshot: a vrf name is a text, not int."),
    (FW1, ["A B"], ValueError, "snapshot() with vrfs does not work on platform 'asa' (FW1)."),
    (R1, ["BLUE", ""], ValueError, "'' is not a vrf name"),
    (N1, ["BLUE", "all", "default"], ValueError, "snapshot: on nxos (N1) the vrf 'all'"),
    (N1, ["default"], ValueError, "snapshot: on nxos the vrf 'default' is the global table"),
])
def test_refused_before_the_session(saved: Path, d: Device, names: object, kind: type, text: str) -> None:
    with pytest.raises(kind) as e:
        snapshot(d, vrfs=names)  # type: ignore[arg-type]
    assert str(e.value).startswith(text) and device.record() == []


def test_vrfs_read_after_the_global_routes_each_once(saved: Path) -> None:
    _write(saved, R1, "show ip route vrf EMPTY", "Routing Table: EMPTY\n\nGateway of last resort is not set\n")
    s = snapshot(R1, vrfs=("BLUE", "EMPTY", "BLUE"))
    assert [e.command for e in device.record()] == ["show ip route", "show ip route vrf BLUE", "show ip route vrf EMPTY",
                                                    "show cdp neighbors detail", "show ip interface brief",
                                                    "show running-config"]
    assert s.vrfs == ["BLUE", "EMPTY"] and s.vrf_routes["EMPTY"] == []
    assert {r["vrf"] for r in s.vrf_routes["BLUE"]} == {"BLUE"} and s.vrf_routes["BLUE"]
    assert repr(s).endswith(" config lines, 2 vrfs)")
    assert repr(snapshot(R1, vrfs=["BLUE"])).endswith(" config lines, 1 vrf)")
    assert repr(snapshot(R1)).endswith(" config lines)")
    with pytest.raises(AttributeError):
        s.vrfs = []  # type: ignore[misc]


def test_a_vrf_without_proof_stops_the_snapshot(saved: Path) -> None:
    with pytest.raises(VrfError) as e:
        snapshot(R1, vrfs=["NOSUCH", "BLUE"])
    assert str(e.value).endswith(".txt. snapshot() returned nothing.") and e.value.vrf == "NOSUCH"
    assert [e.command for e in device.record()] == ["show ip route", "show ip route vrf NOSUCH"]


def test_routes_of_a_snapshot_by_branch() -> None:
    s = _hand({"BLUE": [_row("BLUE", "198.51.100.0")], "EMPTY": []})
    assert len(routes(s, vrf="BLUE")) == 1 and len(routes(s, vrf="EMPTY")) == 0 and len(routes(s)) == 0
    with pytest.raises(VrfError, match=r"It read the vrfs: BLUE, EMPTY\. snapshot\(d, vrfs=\[\.\.\., \"RED\"\]\) "
                                       r"reads it too\.$"):
        routes(s, vrf="RED")
    with pytest.raises(VrfError, match=r"It holds: X\. snapshot\(d, vrfs=\[\"RED\"\]\) reads one\.$"):
        routes(Snapshot("R1", "iosxe", T, [_row("X", "198.51.100.0")], [], [], Config(R1, "", "")), vrf="RED")
    with pytest.raises(VrfError, match=r"the main table only: it was taken with no vrf\. snapshot"):
        routes(_hand(), vrf="RED")


def test_compare_with_vrfs() -> None:
    a = _hand({"BLUE": [_row("BLUE", "198.51.100.0")], "OLD": []})
    b = _hand({"BLUE": [], "NEW": []})
    d = compare(a, b)
    assert (d.vrfs_only_before, d.vrfs_only_after) == (["OLD"], ["NEW"]) and bool(d)
    assert str(d) == ("Routes\n  - S 198.51.100.0/24 via 192.0.2.9 (vrf BLUE)\nVRFs\n"
                      "  OLD: read before only, its routes are not compared\n"
                      "  NEW: read after only, its routes are not compared")
    assert not compare(_hand({"BLUE": []}), _hand({"BLUE": []}))


def test_compare_names_a_vrf_row_by_its_table() -> None:
    # a snapshot made by hand, or a file edited by hand, whose vrf rows carry an empty or another name
    a = _hand({"BLUE": [_row("", "198.51.100.0"), _row("RED", "203.0.113.0")]})
    d = compare(a, _hand({"BLUE": []}))
    assert str(d) == ("Routes\n  - S 198.51.100.0/24 via 192.0.2.9 (vrf BLUE)\n"
                      "  - S 203.0.113.0/24 via 192.0.2.9 (vrf BLUE)")
    assert [r["vrf"] for r in d.routes_removed] == ["BLUE", "BLUE"] and d.routes_added == []
    assert not compare(a, _hand({"BLUE": [_row("BLUE", "198.51.100.0"), _row("", "203.0.113.0")]}))


def test_file_version_2_and_the_loader(tmp_path: Path) -> None:
    f = tmp_path / "s.json"
    _hand().save(str(f))
    assert json.loads(f.read_text(encoding="utf-8"))["version"] == 1
    s = _hand({"BLUE": [_row("BLUE", "198.51.100.0")]})
    s.save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    assert j["version"] == 2 and list(j)[list(j).index("routes") + 1] == "vrfs"
    assert load_snapshot(str(f)) == s
    for version, vrfs, text in [(1, {}, "a file of version 1 holds no 'vrfs'."),
                                (2, None, "'vrfs' is missing, empty, or is not a set of tables by vrf name."),
                                (2, {"A": [1]}, "'vrfs' is missing, empty, or is not a set of tables by vrf name."),
                                (2, {"A B": []}, "'A B' is not a vrf name.")]:
        j["version"], j["vrfs"] = version, vrfs
        f.write_text(json.dumps(j), encoding="utf-8")
        with pytest.raises(ValueError) as e:
            load_snapshot(str(f))
        assert str(e.value) == f"{f} is a damaged snapshot file: {text}"
    # changed 2026-12-14 (DESIGN.md 91.10 1f-9, M37a): version 3 is read now; version 4 is the one refused
    j["version"] = 4
    f.write_text(json.dumps(j), encoding="utf-8")
    with pytest.raises(ValueError, match="reads versions 1, 2 and 3\\.$"):
        load_snapshot(str(f))


def test_save_refuses_a_bad_name(tmp_path: Path) -> None:
    f = tmp_path / "s.json"
    with pytest.raises(ValueError, match="^save: 'A B' is not a vrf name: .* Nothing was written\\.$"):
        _hand({"A B": []}).save(str(f))
    assert not f.exists()


def test_part_d_live_names_a_name_typed_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    # DESIGN.md 90.49 decision 6: the words of part d, live only, after part a
    from bogolang.snapshot import _fail
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    with pytest.raises(VrfError) as e:
        _fail(R1, "show ip route vrf NOPE", "NOPE", "R1 has no vrf 'NOPE'.", snap=True, shared=False, removed=True)
    assert str(e.value) == ("R1 has no vrf 'NOPE'. snapshot() returned nothing. A name typed wrong, or a vrf removed "
                            "since the list was made, is not read: take both pictures with vrfs=vrfs(d).")
