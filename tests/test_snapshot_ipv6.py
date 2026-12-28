"""Step 1f-a of 0.4.0: the IPv6 side of a snapshot, its file (version 3) and compare, on both families (DESIGN.md
91.10 sections 1f-4 to 1f-14; cases X163 to X169, X171 to X178, X183, X185, X186, X190 to X193). Saved answers only
(replay); nothing connects. The answers are those of tests/ipv6_lab, tests/routes6_golden/lab and tests/vrf_golden."""
from __future__ import annotations

import json
import pickle
import re
import shutil
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

import pytest

from bogolang import device, snapshot as snapshot_mod
from bogolang.confobj import Config
from bogolang.device import Device, Row, Session
from bogolang.net import IP
from bogolang.routes import routes
from bogolang.reach import Moment
from bogolang.snapshot import Snapshot, SnapshotDiff, compare, load_snapshot, snapshot

HERE = Path(__file__).parent
GOLDEN = HERE / "vrf_golden"
R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
C6, R6 = "show ipv6 interface brief", "show ipv6 route"
M35 = "warning: {d}: snapshot(): the IPv6 part was not read: {why}. The snapshot holds the IPv4 part only."
U15B = ("it is a snapshot that holds no IPv6 part: it was saved by an earlier version of Bogolang, or built by a "
        "program")
T = "2026-12-14T03:00:00+01:00"
TAKEN = Moment(datetime(2026, 12, 14, tzinfo=timezone.utc))


def u8(folder: Path, d: str, command: str, see: str = "routes") -> str:
    f = folder / d / f"{device._slug(command)}.txt"
    return (f"there is no saved answer for '{command}' under --replay (the file needed is {f}; save the answers again "
            f"with --save-replay to see the IPv6 {see})")


def commands() -> list[str]:
    return [e.command for e in device.record()]


def m35_lines(err: str) -> list[str]:
    return [x for x in err.splitlines() if "snapshot(): the IPv6 part was not read" in x]


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """R1 of the lab (iosxe, every answer of both families, the vrf BLUE) and sw1 of tests/vrf_golden (junos)."""
    answers = tmp_path / "answers"
    monkeypatch.setenv("BOGO_REPLAY", str(answers))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setenv("BOGO_NOW", T)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    shutil.copytree(HERE / "ipv6_lab" / "R1", answers / "R1")
    for f in (HERE / "routes6_golden" / "lab" / "R1").iterdir():
        shutil.copy(f, answers / "R1" / f.name)
    shutil.copytree(GOLDEN / "answers" / "sw1", answers / "sw1")
    return answers


def put(folder: Path, d: str, command: str, text: str) -> None:
    (folder / d / f"{device._slug(command)}.txt").write_bytes(text.encode("utf-8"))


def drop(folder: Path, d: str, command: str) -> None:
    (folder / d / f"{device._slug(command)}.txt").unlink()


def v6(rows: Any) -> list[Any]:
    return [r for r in rows if ":" in r["network"]]


# --- 1f-5, 1f-6: the snapshot -------------------------------------------------------------------------------------

def test_x163_ios_all_read(folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = snapshot(R1)
    assert commands() == ["show ip route", "show cdp neighbors detail", "show ip interface brief",
                          "show running-config", R6, C6]
    assert all(e.ok for e in device.record())
    assert s.families == (4, 6) and s.ipv6_unread == "" and capsys.readouterr().err == ""
    assert v6(s.routes) and s.interfaces[0].columns[-1] == "ipv6_address"
    assert all(r.columns[-1] == "mgmt_addresses" for r in s.neighbors)
    assert s.neighbors[0]["mgmt_addresses"] == "192.0.2.2 2001:db8:0:a::2 fe80::a8bb:ccff:fe00:210"
    f = tmp_path / "s.json"
    s.save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    assert j["version"] == 3 and j["families"] == [4, 6] and "ipv6_unread" not in j
    assert list(j)[:6] == ["format", "version", "device", "ip", "platform", "families"]
    back = load_snapshot(str(f))
    assert back == s and back.families == (4, 6)
    assert routes(back).families == (4, 6)


REFUSED = "% Invalid input detected at '^' marker.\r\n"


def test_x164_ipv6_route_refused(folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(folder, "R1", R6, REFUSED)
    s = snapshot(R1)
    assert s.families == (4,) and s.ipv6_unread.startswith(f"the device refused '{R6}'")
    assert C6 not in commands() and commands()[-1] == R6
    assert not v6(s.routes) and all("ipv6_address" not in r.columns for r in s.interfaces)
    assert [r["mgmt_addresses"] for r in s.neighbors] == ["192.0.2.2", "192.0.2.6", "198.51.100.2"]  # P4
    assert [r["mgmt_address"] for r in s.neighbors] == ["192.0.2.2", "192.0.2.6", "198.51.100.2"]  # D67
    assert m35_lines(capsys.readouterr().err) == [M35.format(d="R1", why=s.ipv6_unread)]
    f = tmp_path / "s.json"
    s.save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    assert j["version"] == 3 and j["families"] == [4] and j["ipv6_unread"] == s.ipv6_unread
    assert list(j)[5:7] == ["families", "ipv6_unread"]
    assert load_snapshot(str(f)) == s


def test_x165_interface_list_not_read_with_a_vrf(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 2026-12-15, V19b (ruled by the orchestrator, reversible by the owner): [down/down] is read now; the refused
    # state of this case is [down/up]
    put(folder, "R1", C6, "Ethernet0/0            [down/up]\r\n    unassigned\r\n")
    s = snapshot(R1, vrfs=["BLUE"])
    assert s.families == (4,) and s.ipv6_unread.startswith(f"line 1 of the answer to '{C6}'")
    assert "show ipv6 route vrf BLUE" not in commands() and commands()[-1] == C6
    assert not v6(s.routes) and not v6(s.vrf_routes["BLUE"]) and s.vrf_routes["BLUE"]
    assert len(m35_lines(capsys.readouterr().err)) == 1


def test_x166_first_vrf_not_read(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    blue = (folder / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
    put(folder, "R1", "show ip route vrf B2", blue.replace("BLUE", "B2"))
    put(folder, "R1", "show ipv6 route vrf B2",
        (folder / "R1" / "show_ipv6_route_vrf_blue.txt").read_text(encoding="utf-8").replace("BLUE", "B2"))
    drop(folder, "R1", "show ipv6 route vrf BLUE")
    s = snapshot(R1, vrfs=["BLUE", "B2"])
    assert s.ipv6_unread == u8(folder, "R1", "show ipv6 route vrf BLUE") and s.families == (4,)
    assert "show ipv6 route vrf B2" not in commands()
    assert not v6(s.vrf_routes["BLUE"]) and not v6(s.vrf_routes["B2"]) and not v6(s.routes)
    err = capsys.readouterr().err
    assert len(m35_lines(err)) == 1 and err.count("warning") == 1  # no M33


def test_x167_a_030_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                           capsys: pytest.CaptureFixture[str]) -> None:
    shutil.copytree(GOLDEN / "answers", tmp_path / "a")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "a"))
    monkeypatch.setattr(device, "_RECORD", [])
    s = snapshot(R1)
    assert s.families == (4,) and s.ipv6_unread == u8(tmp_path / "a", "R1", R6)
    assert R6 not in commands() and len(commands()) == 4
    assert m35_lines(capsys.readouterr().err) == [M35.format(d="R1", why=s.ipv6_unread)]
    assert all(":" not in r["mgmt_addresses"] for r in s.neighbors)


def test_x185_no_interface_list_file(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    drop(folder, "R1", C6)
    s = snapshot(R1)
    assert s.families == (4,) and s.ipv6_unread == u8(folder, "R1", C6, "addresses")  # U8a
    assert commands()[-1] == R6 and not v6(s.routes)
    assert len(m35_lines(capsys.readouterr().err)) == 1


def test_x168_junos_030_answers(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = snapshot(SW1)
    assert s.families == (4, 6) and capsys.readouterr().err == ""
    assert len(commands()) == 4  # no new command for parts (1) and (2)
    assert len(v6(s.routes)) == 2
    got = {r["interface"]: r["ipv6_address"] for r in s.interfaces}
    assert "fe80::5254:ff:fe12:bdfe/64 fec0::a:0:0:4/64" in got.values()
    assert all(v == "" for k, v in got.items() if "." not in k)
    assert all(r.columns[-1] == "mgmt_addresses" for r in s.neighbors)


def bogo_a(folder: Path) -> None:
    for f in (HERE / "ipv6_lab" / "vrf6" / "SW1").glob("*bogo_a*"):
        shutil.copy(f, folder / "sw1" / f.name)


A4 = "show route active-path table BOGO-A.inet.0 | display xml"
A6 = "show route active-path table BOGO-A.inet6.0 | display xml"


def test_x190_junos_vrf_all_read(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bogo_a(folder)
    s = snapshot(SW1, vrfs=["BOGO-A"])
    assert commands()[-1] == A6 and commands()[1] == A4
    assert s.families == (4, 6) and capsys.readouterr().err == ""
    rows = s.vrf_routes["BOGO-A"]
    kinds = [":" in r["network"] for r in rows]
    assert kinds == sorted(kinds)  # IPv4 rows, then IPv6 rows


def no_inet6(folder: Path) -> None:
    f = folder / "sw1" / "show_route_active_path_display_xml.txt"
    text = f.read_text(encoding="utf-8")
    six = text.index("<table-name>inet6.0</table-name>")
    a, b = text.rindex("<route-table>", 0, six), text.index("</route-table>", six) + len("</route-table>")
    assert text.index("<table-name>inet.0</table-name>") < a
    f.write_text(text[:a] + text[b:], encoding="utf-8")


def test_x190_junos_global_judged_first(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bogo_a(folder)
    no_inet6(folder)
    s = snapshot(SW1, vrfs=["BOGO-A"])
    assert s.families == (4,) and "inet6.0" in s.ipv6_unread
    assert A6 not in commands()
    assert m35_lines(capsys.readouterr().err) == [M35.format(d="sw1", why=s.ipv6_unread)]


def test_x186_junos_inet6_value_not_read(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bogo_a(folder)
    f = folder / "sw1" / "show_interfaces_terse_display_xml.txt"
    f.write_text(f.read_text(encoding="utf-8").replace("fe80::5254:ff:fe12:bdfe/64", "192.0.2.1/24", 1),
                 encoding="utf-8")
    s = snapshot(SW1, vrfs=["BOGO-A"])
    assert s.families == (4,) and "holds an inet6 address Bogolang cannot read: '192.0.2.1/24'" in s.ipv6_unread
    assert A6 not in commands() and len(commands()) == 5  # 0.3.0's commands only
    assert all("ipv6_address" not in r.columns for r in s.interfaces)
    assert len(m35_lines(capsys.readouterr().err)) == 1


def test_x191_config_fails_after_no_inet6(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # the configuration read fails as 0.3.0 fails it: no saved answer for it under --replay (a RuntimeError)
    drop(folder, "sw1", "show configuration")
    with pytest.raises(Exception) as before:
        snapshot(SW1)
    no_inet6(folder)
    with pytest.raises(Exception) as after:
        snapshot(SW1)
    assert type(after.value) is type(before.value) and str(after.value) == str(before.value)
    assert capsys.readouterr().err.count("IPv6") == 0


@pytest.mark.parametrize("name, platform, ip", [("N1", "nxos", "192.0.2.21"), ("FW1", "asa", "192.0.2.31")])
def test_x169_nxos_and_asa_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, platform: str,
                                     ip: str, capsys: pytest.CaptureFixture[str]) -> None:
    shutil.copytree(GOLDEN / "answers", tmp_path / "a")
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "a"))
    monkeypatch.setenv("BOGO_NOW", T)
    monkeypatch.setattr(device, "_RECORD", [])
    want = json.loads((GOLDEN / f"{platform}-1.json").read_text(encoding="utf-8"))
    s = snapshot(Device(name=name, ip=IP(want["ip"]), platform=platform))
    assert s.families is None and s.ipv6_unread == ""
    assert not any(c.startswith("show ipv6") for c in commands())
    assert all("mgmt_addresses" not in r.columns for r in s.neighbors)
    f = tmp_path / "s.json"
    s.save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    for k in ("taken", "config_taken"):
        j[k] = want[k]
    assert json.dumps(j, indent=1, ensure_ascii=False) == json.dumps(want, indent=1, ensure_ascii=False)
    assert routes(s).ipv6_unread == f"on platform {platform} this version of Bogolang reads the IPv4 table only"
    assert capsys.readouterr().err == ""


# --- 1f-4, 1f-8, 1f-9, 1f-10: objects and files -------------------------------------------------------------------

def test_x171_030_files_load(tmp_path: Path) -> None:
    s = load_snapshot(str(GOLDEN / "ios-1.json"))
    assert s.families is None and s.ipv6_unread == ""
    assert routes(s).families == (4,) and routes(s).ipv6_unread == U15B
    n = load_snapshot(str(GOLDEN / "nxos-1.json"))
    assert routes(n).ipv6_unread == "on platform nxos this version of Bogolang reads the IPv4 table only"
    j = json.loads((GOLDEN / "ios-1.json").read_text(encoding="utf-8"))
    j["version"], j["vrfs"] = 2, {"A": []}
    f = tmp_path / "v2.json"
    f.write_text(json.dumps(j, indent=1), encoding="utf-8")
    s2 = load_snapshot(str(f))
    assert s2.families is None and routes(s2).ipv6_unread == U15B


def v3(tmp_path: Path, **change: Any) -> Path:
    j = json.loads((GOLDEN / "iosxe-1.json").read_text(encoding="utf-8"))
    j = {**{k: j[k] for k in list(j)[:5]}, "families": [4, 6], **{k: j[k] for k in list(j)[5:]}}
    j["version"] = 3
    for k, v in change.items():
        if v is None:
            j.pop(k, None)
        else:
            j[k] = v
    f = tmp_path / "f.json"
    f.write_text(json.dumps(j, indent=1), encoding="utf-8")
    return f


DAMAGED = "{p} is a damaged snapshot file: "


@pytest.mark.parametrize("change, message", [
    ({"version": 4}, "{p} is a snapshot of version 4; this Bogolang reads versions 1, 2 and 3."),
    ({"version": 2, "vrfs": {"A": []}}, DAMAGED + "a file of version 2 holds no 'families'."),
    ({"version": 1, "families": None, "ipv6_unread": "x"}, DAMAGED + "a file of version 1 holds no 'ipv6_unread'."),
    ({"families": None}, DAMAGED + "'families' is neither [4, 6] nor [4]."),
    ({"families": [6, 4]}, DAMAGED + "'families' is neither [4, 6] nor [4]."),
    ({"families": [4]}, DAMAGED + "'ipv6_unread' does not agree with 'families'."),
    ({"families": [4], "ipv6_unread": ""}, DAMAGED + "'ipv6_unread' does not agree with 'families'."),
    ({"ipv6_unread": "a reason"}, DAMAGED + "'ipv6_unread' does not agree with 'families'."),
    ({"vrfs": {}}, DAMAGED + "a file of version 2 holds a 'vrfs' table of one or more vrf names, each with a "
                             "list of route rows."),
], ids=["M37a", "M37b-families", "M37b-unread", "M37c-none", "M37c-order", "M37d-none", "M37d-empty",
        "M37d-46", "vrfs-empty"])
def test_x172_damaged_files(tmp_path: Path, change: dict[str, Any], message: str) -> None:
    f = v3(tmp_path, **change)
    with pytest.raises(ValueError) as e:
        load_snapshot(str(f))
    if change == {"vrfs": {}}:  # the sentence of today for version 2 (90.48), whatever its words
        j = json.loads(f.read_text(encoding="utf-8"))
        j.pop("families")
        j["version"] = 2
        f2 = tmp_path / "v2.json"
        f2.write_text(json.dumps(j, indent=1), encoding="utf-8")
        with pytest.raises(ValueError) as today:
            load_snapshot(str(f2))
        assert str(e.value) == str(today.value).replace(str(f2), str(f))
    else:
        assert str(e.value) == message.format(p=str(f))


def test_x172_version_3_of_nxos_loads(tmp_path: Path) -> None:
    j = json.loads((GOLDEN / "nxos-1.json").read_text(encoding="utf-8"))
    j = {**{k: j[k] for k in list(j)[:5]}, "families": [4], "ipv6_unread": "r", **{k: j[k] for k in list(j)[5:]}}
    j["version"] = 3
    f = tmp_path / "n.json"
    f.write_text(json.dumps(j, indent=1), encoding="utf-8")
    assert load_snapshot(str(f)).families == (4,)


def hand(platform: str = "iosxe", **kw: Any) -> Snapshot:
    return Snapshot("R1", platform, TAKEN, [], [], [], Config(R1, "", ""), **kw)


M40 = "Snapshot: families is None, (4,) or (4, 6), not {v}."
M39 = ("Snapshot: families=(4,) needs ipv6_unread, the reason the IPv6 part is not there. Give it, or leave families "
       "out.")
M41 = "Snapshot: ipv6_unread is given only with families=(4,), not with families={v}."


@pytest.mark.parametrize("kw, message", [
    ({"families": (4,)}, M39),
    ({"families": (4,), "ipv6_unread": ""}, M39),
    ({"families": [4, 6]}, M40.format(v=[4, 6])),
    ({"families": (6,)}, M40.format(v=(6,))),
    ({"families": (4.0,)}, M40.format(v=(4.0,))),
    ({"families": [4]}, M40.format(v=[4])),
    ({"families": (4, 6), "ipv6_unread": "r"}, M41.format(v=(4, 6))),
    ({"ipv6_unread": "r"}, M41.format(v=None)),
])
def test_x173_by_hand(kw: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError) as e:
        hand(**kw)
    assert str(e.value) == message


def test_x173_neither(tmp_path: Path) -> None:
    s = hand("ios")
    f = tmp_path / "s.json"
    s.save(str(f))
    assert json.loads(f.read_text(encoding="utf-8"))["version"] == 1
    assert routes(s).ipv6_unread == U15B


def test_x192_the_table_of_1f_8(tmp_path: Path) -> None:
    for n, extra in ((1, {}), (2, {"vrfs": {"A": []}})):
        j = json.loads((GOLDEN / "iosxe-1.json").read_text(encoding="utf-8"))
        if extra:
            j["version"] = 2
            j = {**{k: j[k] for k in list(j)[:list(j).index("routes") + 1]}, **extra,
                 **{k: j[k] for k in list(j)[list(j).index("routes") + 1:]}}
        src, out = tmp_path / f"v{n}.json", tmp_path / f"v{n}-again.json"
        src.write_text(json.dumps(j, indent=1, ensure_ascii=False), encoding="utf-8")
        load_snapshot(str(src)).save(str(out))
        assert out.read_bytes() == src.read_bytes()
    f = tmp_path / "n4.json"
    hand("ios", families=(4,), ipv6_unread="a reason").save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    assert (j["version"], j["families"], j["ipv6_unread"]) == (3, [4], "a reason")
    s = hand("nxos", families=(4, 6))
    s.save(str(f))
    assert json.loads(f.read_text(encoding="utf-8"))["version"] == 3
    back = load_snapshot(str(f))
    assert back == s and routes(back).families == (4, 6)


def test_x193_pickles_of_030(tmp_path: Path) -> None:
    s = hand("ios")
    for k in ("families", "ipv6_unread"):
        s.__dict__.pop(k, None)
    s2 = pickle.loads(pickle.dumps(s))
    assert s2.families is None and s2.ipv6_unread == ""
    d = compare(hand(), hand())
    for k in ("ipv6_not_read_before", "ipv6_not_read_after", "_ipv6"):
        d.__dict__.pop(k, None)
    d2 = pickle.loads(pickle.dumps(d))
    assert d2.ipv6_not_read_before == "" and d2.ipv6_not_read_after == "" and str(d2) == "No difference."


def route(network: str, length: str, via: str, vrf: str = "") -> Row:
    r = {"protocol": "S", "type": "", "network": network, "prefix_length": length, "distance": "1", "metric": "0",
         "nexthop_ip": via, "nexthop_if": ""}
    return Row({"vrf": vrf, **r} if vrf else r)


def test_x183_vrf_table_ipv6_only_or_empty(tmp_path: Path) -> None:
    six = [route("2001:db8:1::", "48", "2001:db8::1", "A")]
    for table in (six, []):
        s = hand(families=(4, 6), vrf_routes={"A": table})
        f = tmp_path / "s.json"
        s.save(str(f))
        back = load_snapshot(str(f))
        assert [str(r.net) for r in routes(back, vrf="A")] == ["2001:db8:1::/48"][:len(table)]
        assert not compare(s, back)


# --- 1f-11 to 1f-13: compare -----------------------------------------------------------------------------------------

def iface(name: str, ip: str, status: str, a6: str | None) -> Row:
    r = {"interface": name, "ip_address": ip, "status": status, "proto": status}
    return Row({**r, "ipv6_address": a6} if a6 is not None else r)


V4 = [route("203.0.113.0", "24", "192.0.2.9")]
SIDES: dict[str, dict[str, Any]] = {
    "R": {"families": (4, 6)},
    "N": {"families": (4,), "ipv6_unread": "REASON"},
    "O": {},
}


def side(kind: str, routes6: list[Row] | None = None) -> Snapshot:
    rows = list(V4) + (routes6 or [])
    return Snapshot("R1", "iosxe", TAKEN, rows, [], [], Config(R1, "", ""), **SIDES[kind])


@pytest.mark.parametrize("a, b, text", [
    ("R", "R", "No difference."),
    ("R", "N", "IPv6\n  not read after: REASON"),
    ("R", "O", f"IPv6\n  not read after: {U15B}"),
    ("N", "R", "IPv6\n  not read before: REASON"),
    ("N", "N", "No difference."),
    ("N", "O", "No difference."),
    ("O", "R", f"IPv6\n  not read before: {U15B}"),
    ("O", "N", "No difference."),
    ("O", "O", "No difference."),
])
def test_x174_nine_cells(a: str, b: str, text: str) -> None:
    d = compare(side(a), side(b))
    assert str(d) == text and bool(d) is (text != "No difference.")


def test_x175_r_and_r() -> None:
    gone = [route("2001:db8:1::", "48", "2001:db8::1")]
    a = Snapshot("R1", "iosxe", TAKEN, V4 + gone, [], [iface("Gi1", "192.0.2.1", "up", "FE80::1")],
                 Config(R1, "", ""), families=(4, 6))
    b = Snapshot("R1", "iosxe", TAKEN, V4, [], [iface("Gi1", "192.0.2.1", "up", "FE80::1 2001:DB8::1"),
                                            iface("Gi2", "192.0.2.5", "up", "")], Config(R1, "", ""), families=(4, 6))
    old = compare(Snapshot("R1", "iosxe", TAKEN, V4, [], [iface("Gi1", "192.0.2.1", "up", None)], Config(R1, "", "")),
                  Snapshot("R1", "iosxe", TAKEN, V4, [], [iface("Gi1", "192.0.2.1", "up", None),
                                                      iface("Gi2", "192.0.2.5", "up", None)], Config(R1, "", "")))
    plus = [x for x in str(old).splitlines() if x.startswith("  + Gi2")]
    assert plus == ["  + Gi2 192.0.2.5 up/up"]  # the + line byte for byte as 0.3.0 writes it
    assert str(compare(a, b)) == ("Routes\n  - S 2001:db8:1::/48 via 2001:db8::1\nInterfaces\n" + plus[0] + "\n"
                                  "  ~ Gi1: 192.0.2.1 up/up ipv6 FE80::1, now 192.0.2.1 up/up ipv6 FE80::1 2001:DB8::1")


def test_x176_n_and_n() -> None:
    a = side("N")
    b = Snapshot("R1", "iosxe", TAKEN, list(V4), [], [], Config(R1, "", ""), families=(4,), ipv6_unread="OTHER")
    d = compare(a, b)
    assert str(d) == "No difference." and not d
    assert (d.ipv6_not_read_before, d.ipv6_not_read_after) == ("REASON", "OTHER")


def test_x177_r_then_n() -> None:
    d = compare(side("R", [route("2001:db8:1::", "48", "2001:db8::1")]), side("N"))
    assert str(d) == "IPv6\n  not read after: REASON"
    assert all(":" not in r["network"] for r in d.routes_removed)


def test_x178_two_030_files_as_030() -> None:
    g = json.loads((GOLDEN / "iosxe.json").read_text(encoding="utf-8"))
    d = compare(load_snapshot(str(GOLDEN / "iosxe-1.json")), load_snapshot(str(GOLDEN / "iosxe-2.json")))
    assert str(d) == g["compare"]["str"] and isinstance(d, SnapshotDiff)
    assert re.search(r"^  ~ GigabitEthernet0/0/1: 10\.20\.30\.1 up/up, now 10\.20\.30\.1 down/down$", str(d), re.M)


# --- 2026-12-14, fix round (the orchestrator's rulings R1, R2, R5, R6, R8, R9; each reversible by the owner) --------

C4 = "show ip interface brief"


class Fake:
    """A transport that answers from a dict (an exception is raised) and records what was sent; close() raises
    closing when it is given. Nothing connects."""

    handed = False
    before: tuple[str, ...] = ()
    last_prompt = ""

    def __init__(self, answers: dict[str, object], closing: BaseException | None = None) -> None:
        self.answers, self.closing = answers, closing
        self.sent: list[str] = []

    def send(self, command: str, change: bool = False) -> str:
        self.sent.append(command)
        a = self.answers[command]
        if isinstance(a, BaseException):
            raise a
        return str(a)

    def close(self) -> None:
        if self.closing is not None:
            raise self.closing


def lab_answers(folder: Path, vrfs: tuple[str, ...] = ()) -> dict[str, object]:
    by_slug = {f.stem: f.read_text(encoding="utf-8") for f in (folder / "R1").iterdir()}
    out: dict[str, object] = {c: by_slug[device._slug(c)] for c in
                              ("show ip route", "show cdp neighbors detail", C4, "show running-config", R6, C6)}
    for n in vrfs:
        out[f"show ip route vrf {n}"] = by_slug["show_ip_route_vrf_blue"].replace("BLUE", n)
        out[f"show ipv6 route vrf {n}"] = by_slug["show_ipv6_route_vrf_blue"].replace("BLUE", n)
    return out


def faked(monkeypatch: pytest.MonkeyPatch, answers: dict[str, object], closing: BaseException | None = None) -> Fake:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    t = Fake(answers, closing)
    monkeypatch.setattr(snapshot_mod, "ssh", lambda d: Session(d, t))
    return t


def test_r1_close_error_after_an_ipv6_failure_is_in_the_reason(folder: Path, monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    answers = lab_answers(folder)
    answers[R6] = REFUSED
    faked(monkeypatch, answers)
    why = snapshot(R1).ipv6_unread
    assert why.startswith(f"the device refused '{R6}'")
    capsys.readouterr()
    faked(monkeypatch, answers, closing=OSError("Socket is closed."))
    s = snapshot(R1)  # G8: the IPv4 side is kept, the close error added to the reason, never raised
    assert s.families == (4,) and s.ipv6_unread == why + "; closing the session then failed: OSError: Socket is closed"
    assert not v6(s.routes) and all("ipv6_address" not in r.columns for r in s.interfaces)
    assert m35_lines(capsys.readouterr().err) == [M35.format(d="R1", why=s.ipv6_unread)]


def test_r1_close_error_with_no_ipv6_failure_raises_as_in_030(folder: Path, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    t = faked(monkeypatch, lab_answers(folder), closing=OSError("gone"))
    with pytest.raises(OSError, match="^gone$"):
        snapshot(R1)
    assert t.sent[-1] == C6 and capsys.readouterr().err == ""
    answers = lab_answers(folder)
    answers["show running-config"] = RuntimeError("the IPv4 read failed")  # as a with block: close() goes up
    faked(monkeypatch, answers, closing=OSError("gone"))
    with pytest.raises(OSError, match="^gone$") as e:
        snapshot(R1)
    assert isinstance(e.value.__context__, RuntimeError)


def test_r2_merge_of_two_thousand_interfaces_is_fast() -> None:
    from bogolang.snapshot import _merge6
    rows4 = [Row({"interface": f"Vlan{k}", "ip_address": "unassigned", "status": "up", "proto": "up"})
             for k in range(1, 2001)]
    rows6 = [Row({"interface": f"Vl{k}", "ipv6_address": f"FE80::{k:x}"}) for k in range(2000, 0, -1)]
    start = time.perf_counter()
    column, why = _merge6(rows4, rows6, C4, C6)
    assert why == "" and column[0] == "FE80::1" and column[-1] == "FE80::7d0"
    assert time.perf_counter() - start < 3.0  # generous: the merge takes a few hundredths of a second


def test_r2_merge_same_outcomes_and_order() -> None:
    from bogolang.snapshot import _merge6

    def r4(*names: str) -> list[Row]:
        return [Row({"interface": n, "ip_address": "unassigned", "status": "up", "proto": "up"}) for n in names]

    def r6(*pairs: tuple[str, str]) -> list[Row]:
        return [Row({"interface": n, "ipv6_address": a}) for n, a in pairs]

    # each IPv4 row takes the first IPv6 row of the same interface not yet taken (D44, D56)
    assert _merge6(r4("Te1/0/1", "TenGigabitEthernet1/0/1"), r6(("TenGigabitEthernet1/0/1", "A"), ("Te1/0/1", "B")),
                   C4, C6) == (["A", "B"], "")
    assert _merge6(r4("x:y", "X:Y"), r6(("X:Y", "B"), ("x:y", "A")), C4, C6) == (["A", "B"], "")  # exact text
    assert _merge6(r4("Gi1", "Gi2"), r6(("Gi1", "A")), C4, C6) == ([], u16("Gi2", C4, C6))  # the first IPv4 row left
    assert _merge6(r4("Gi1"), r6(("Gi9", ""), ("Gi1", "A"), ("Gi8", "")), C4, C6) == ([], u16("Gi9", C6, C4))


def u16(name: str, first: str, second: str) -> str:
    return f"the interface '{name}' is in the answer to '{first}' and not in the answer to '{second}'"


def test_r5_u16_keeps_no_ipv6_route_and_sends_no_vrf_command(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF58, PF59c: a U16 ends the IPv6 side: no global IPv6 row kept, the IPv6 VRF command not sent
    v4 = (folder / "R1" / "show_ip_interface_brief.txt").read_bytes().decode("ascii")
    put(folder, "R1", C4, v4.replace("Loopback2  ", "Loopback9  ", 1))
    s = snapshot(R1, vrfs=["BLUE"])
    assert s.families == (4,) and s.ipv6_unread == u16("Loopback9", C4, C6)
    assert not v6(s.routes) and not v6(s.vrf_routes["BLUE"]) and s.vrf_routes["BLUE"]
    assert "show ipv6 route vrf BLUE" not in commands() and commands()[-1] == C6
    assert len(m35_lines(capsys.readouterr().err)) == 1


@pytest.mark.parametrize("change, message", [
    ({"ipv6_unread": ""}, DAMAGED + "'ipv6_unread' does not agree with 'families'."),  # [4, 6] and the key: F1
    ({"version": 2, "vrfs": {"A": []}, "ipv6_unread": "x"}, DAMAGED + "a file of version 2 holds no 'families'."),
], ids=["M37d-F1", "M37b-order"])
def test_r5_loader_f1_and_m37b_order(tmp_path: Path, change: dict[str, Any], message: str) -> None:
    f = v3(tmp_path, **change)
    with pytest.raises(ValueError) as e:
        load_snapshot(str(f))
    assert str(e.value) == message.format(p=str(f))


def test_r5_a_030_pickled_diff_with_a_changed_interface_prints() -> None:
    # PF104c: SnapshotDiff._ipv6 has a class default, so a diff pickled by 0.3.0 prints its ~ line as 0.3.0
    a = Snapshot("R1", "iosxe", TAKEN, V4, [], [iface("Gi1", "192.0.2.1", "up", None)], Config(R1, "", ""))
    b = Snapshot("R1", "iosxe", TAKEN, V4, [], [iface("Gi1", "192.0.2.1", "down", None)], Config(R1, "", ""))
    d = compare(a, b)
    for k in ("ipv6_not_read_before", "ipv6_not_read_after", "_ipv6"):
        d.__dict__.pop(k, None)
    d2 = pickle.loads(pickle.dumps(d))
    assert str(d2) == "Interfaces\n  ~ Gi1: 192.0.2.1 up/up, now 192.0.2.1 down/down"


M42 = "Snapshot: ipv6_unread is a text, the reason the IPv6 part is not there, not {t}."


@pytest.mark.parametrize("kw, message", [
    ({"families": (4,), "ipv6_unread": 5}, M42.format(t="int")),
    ({"families": (4,), "ipv6_unread": b"r"}, M42.format(t="bytes")),
    ({"ipv6_unread": None}, M42.format(t="NoneType")),
    ({"families": (4, 6), "ipv6_unread": 0}, M42.format(t="int")),
    ({"families": (4,), "ipv6_unread": 0}, M42.format(t="int")),  # before M39
    ({"ipv6_unread": 5}, M42.format(t="int")),  # before M41
    ({"families": [4], "ipv6_unread": 5}, M40.format(v=[4])),  # M40 is checked first
])
def test_r6_ipv6_unread_must_be_a_text(kw: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError) as e:
        hand(**kw)
    assert str(e.value) == message


def test_r8_saved_warnings_for_the_ipv4_and_the_ipv6_file(folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    saved = tmp_path / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(saved))
    monkeypatch.setattr(snapshot_mod, "_SAVED", {})
    faked(monkeypatch, lab_answers(folder, ("A-1", "A_1")))
    s = snapshot(R1, vrfs=["A-1", "A_1"])
    assert s.families == (4, 6)
    err = capsys.readouterr().err.splitlines()
    files = [saved / "R1" / f"{device._slug(c)}.txt" for c in ("show ip route vrf A_1", "show ipv6 route vrf A_1")]
    assert files[0].name == "show_ip_route_vrf_a_1.txt"
    assert [x.split(" of the vrf ")[0] for x in err] == [f"warning: the saved answer {f}" for f in files]
    assert all("of the vrf 'A_1' replaces the one of the vrf 'A-1' written in this run" in x for x in err)


def test_r9_ipv6_rows_left_out_of_either_side_when_one_did_not_read_ipv6() -> None:
    six = [route("2001:db8:1::", "48", "2001:db8::1")]
    for a, b in (("R", "O"), ("O", "R"), ("N", "O"), ("O", "N"), ("R", "N"), ("N", "R")):
        d = compare(side(a, six if a != "R" else []), side(b, six if b != "R" else []))
        assert not d.routes_added and not d.routes_removed, (a, b)  # program-built rows on N or O left out
        d = compare(side(a, six), side(b, []))
        assert not d.routes_removed, (a, b)
    # cell O/O stays 0.3.0's, byte for byte: two sides with families None compare every row (1f-12)
    assert str(compare(side("O", six), side("O"))) == "Routes\n  - S 2001:db8:1::/48 via 2001:db8::1"
