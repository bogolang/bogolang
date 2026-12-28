"""Independent tests of step 1f-a of 0.4.0: the snapshot, its file and compare, on both families (DESIGN.md 91.10
sections 2 (G9 to G13), 5.3 item 1e-5 (the column mgmt_addresses, built with 1f-a), 6, 8 (U8, U8a, U15b, M35 to
M41), 9 (D22, D23, D34, D35, D38, D39, D64 to D67), 10 item 13 and 14, 11 (X163 to X178, X183, X185, X186, X190 to
X193), 12 (PF58, PF59, PF64 to PF68, PF71, PF96, PF101 to PF104, PF108 to PF110)).

Written from the contract only, by a worker who never read the code of step 1f-a. The builder may not edit this
file: a disagreement goes to the orchestrator with both readings. The readings taken where the contract can be
read two ways are listed in the notes of the test writer, kept outside the repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): what 0.3.0 did and step 1f-a must keep (6.3 "What stays as 0.3.0": every
  IPv4 row and its order, T6.20, the version 1 and 2 files, how they load and how they are saved again, compare of
  two 0.3.0 files byte for byte, nxos, asa and aireos snapshots unchanged). They compare with
  tests/pair2_golden/today.json and tests/pair2_golden/files, captured once at 9371b88 by
  tests/pair2_golden/capture.py. They pass today.
- NEW (every other test): the behaviour of 1f-a. They fail today, because the feature is missing.

Planted faults and the tests that catch them:
- PF58 (readable IPv6 rows kept when another IPv6 part was not read): test_X165_*, test_X166_*.
- PF59 (IPv6 commands sent after a failure): test_X164_*, test_X166_*, test_X165_*.
- PF64 (the file version chosen by platform or origin): test_X169_*, test_X192_*.
- PF65 (a version 1 or 2 file loaded with families not None): test_X171_*, test_X192_*.
- PF66 (compare comparing IPv6 when one side did not read it): test_X177_*.
- PF67 (the section printed in cell N/N): test_X174_nine_cells[N-N], test_X176_*.
- PF68 (bool false with the section printed): test_X174_nine_cells.
- PF71 (families a list on Snapshot): test_X173_*.
- PF96 (an IPv6 interface command sent to nxos): test_X169_*.
- PF101 (mgmt_addresses added to nxos or aireos rows): test_X169_*.
- PF102 (the ~ line changed when IPv6 is not compared): test_stays_compare_of_0_3_0_files, test_X177_*.
- PF103 (M35 printed twice, or M33 printed by a snapshot): test_X164_*, test_X166_*.
- PF104 (a pickled 0.3.0 Snapshot or SnapshotDiff raising AttributeError): test_X193_*.
- PF108 (the IPv6 parts judged in another order, or M35 before the snapshot is complete): test_X165_*,
  test_X186_*, test_X190_*, test_stays_X191_*.
- PF109 (the + or - interface line changed): test_X175_*.
- PF110 (an IPv6 address kept in mgmt_addresses when the IPv6 side is not read): test_X164_*, test_X167_*,
  test_mgmt_addresses_junos.

Nothing is contacted: saved answers under BOGO_REPLAY, and the live transport replaced by a function that fails.
"""
from __future__ import annotations

import copy
import json
import pickle
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "pair2_golden"
FILES = GOLDEN / "files"
sys.path.insert(0, str(GOLDEN))
sys.path.insert(0, str(TESTS / "pair1_golden"))

import p1_answers as P1  # noqa: E402
import p2_answers as A  # noqa: E402
import p2_help as H  # noqa: E402
from bogolang.net import IP, Net  # noqa: E402
from bogolang.routes import routes  # noqa: E402
from bogolang.snapshot import Snapshot, SnapshotDiff, compare, load_snapshot, snapshot  # noqa: E402

V0 = ["show ip route", "show cdp neighbors detail", "show ip interface brief", "show running-config"]
V6_CMDS = ["show ipv6 route", "show ipv6 interface brief"]
LAB_MGMT = ["192.0.2.2 2001:db8:0:a::2 fe80::a8bb:ccff:fe00:210", "192.0.2.6 2001:db8:0:b::2 fe80::2",
            "198.51.100.2 2001:db8:0:100::2 fe80::a8bb:ccff:fe00:230"]
LAB_MGMT4 = ["192.0.2.2", "192.0.2.6", "198.51.100.2"]
KEYS2 = ["format", "version", "device", "ip", "platform", "taken", "routes", "vrfs", "neighbors", "interfaces",
         "config", "config_taken"]
A6 = IP("2001:db8::1")
U6_ROUTES = H.u6_refused("show ipv6 route")
ALL_FILES = sorted(GOLDEN.joinpath("files").glob("*.json"))
if len(ALL_FILES) < 12:
    raise AssertionError(f"tests/pair2_golden/files holds {len(ALL_FILES)} files: the golden is damaged")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    r = tmp_path / "answers"
    H.setup(r, monkeypatch)
    return r


def take(root: Path, name: str, monkeypatch: pytest.MonkeyPatch,
         change: dict[str, str | None] | None = None) -> tuple[Any, Path]:
    folder = H.place(root, name, monkeypatch, change)
    return snapshot(H.dev(name), vrfs=list(A.SETS[name]["vrfs"])), folder


def same_bytes(saved: Path, original: Path) -> bool:
    """The same bytes, line ends apart: save writes the line end of the system it runs on (0.3.0 does so), and the
    files of tests/pair2_golden/files were written on Windows. So: the bytes of the original with its line ends made
    those of this system, and a second load and save gives the very bytes of the first."""
    again = saved.with_name(saved.stem + "-again.json")
    load_snapshot(str(saved)).save(str(again))
    return (again.read_bytes() == saved.read_bytes()
            and saved.read_bytes().replace(b"\r\n", b"\n") == original.read_bytes().replace(b"\r\n", b"\n"))


def keys_of(path: Path) -> list[tuple[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=list)


def saved_keys(s: Any, tmp: Path) -> list[tuple[str, Any]]:
    p = tmp / "s.json"
    s.save(str(p))
    return keys_of(p)


def v3_keys(families: list[int], unread: bool, vrfs: bool) -> list[str]:
    k = [x for x in KEYS2 if x != "vrfs" or vrfs]
    i = k.index("platform") + 1
    return k[:i] + ["families"] + (["ipv6_unread"] if unread else []) + k[i:]


def m19(reason: str, d: str = "R1") -> str:
    return (f"The routing table built from a snapshot of {d} was not read for IPv6: {reason}. lookup({A6}) cannot say "
            "whether a route exists.")


def check_ipv4_part(s: Any, g: dict[str, Any]) -> None:
    """6.3 What stays: every IPv4 row and its order, first; interface rows and neighbour rows with their 0.3.0
    columns and values (a new column, ipv6_address or mgmt_addresses, set aside)."""
    r = g["result"]
    assert H.rows(s.routes)[:len(r["routes"])] == r["routes"]
    for name, t in r["vrf_routes"].items():
        assert H.rows(s.vrf_routes[name])[:len(t)] == t
    assert H.without(H.rows(s.interfaces), "ipv6_address") == r["interfaces"]
    assert H.without(H.rows(s.neighbors), "mgmt_addresses") == r["neighbors"]
    assert len(s.config.lines) == r["config_lines"]


def check_ipv6_not_read(s: Any, g: dict[str, Any], why: str, err: str, d: str = "R1") -> None:
    """1f-6: families (4,), its reason, no IPv6 value anywhere (no IPv6 row, no ipv6_address column, IPv4 addresses
    only in mgmt_addresses), one M35 line, never M33."""
    r = g["result"]
    assert s.families == (4,) and type(s.families) is tuple
    assert s.ipv6_unread == why
    assert H.rows(s.routes) == r["routes"]
    assert {k: H.rows(v) for k, v in s.vrf_routes.items()} == r["vrf_routes"]
    assert H.rows(s.interfaces) == r["interfaces"]
    assert H.without(H.rows(s.neighbors), "mgmt_addresses") == r["neighbors"]
    assert all(":" not in x["mgmt_addresses"] for x in s.neighbors)
    assert err.splitlines() == [H.m35(d, why)]


# ==================================================================================================
# STAYS
# ==================================================================================================

@pytest.mark.parametrize("name", sorted(n for n in A.SETS if not n.startswith("reader ")))
def test_stays_the_ipv4_part(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                             name: str) -> None:
    # 6.3 What stays (G10, T6.20): the IPv4 commands first, in 0.3.0's order; every IPv4 row; a failed IPv4 read
    # raises as in 0.3.0, word for word, with no M35 (1f-5)
    folder = H.place(root, name, monkeypatch)
    g = H.gold(name, root)
    if "raises" in g:
        with pytest.raises(Exception) as e:
            snapshot(H.dev(name), vrfs=list(A.SETS[name]["vrfs"]))
        assert [type(e.value).__name__, str(e.value)] == g["raises"]
        assert H.record() == g["record"]
        assert capsys.readouterr().err == g["stderr"]
        return
    s = snapshot(H.dev(name), vrfs=list(A.SETS[name]["vrfs"]))
    check_ipv4_part(s, g)
    assert H.record()[:len(g["record"])] == g["record"]
    assert folder.exists()


@pytest.mark.parametrize("path", [p.relative_to(TESTS.parent).as_posix() for p in
                                  sorted(TESTS.joinpath("vrf_golden").glob("*-[12].json"))
                                  + sorted(TESTS.parent.joinpath("examples", "snapshot_compare", "before").glob("*.json"))
                                  + ALL_FILES])
def test_stays_load_and_save_again(tmp_path: Path, path: str) -> None:
    # 6.3, G13, P6: a version 1 or 2 file loads, and saved again gives the bytes 9371b88 gave (for the files written
    # by 0.3.0's save, the bytes of the file itself)
    g = H.TODAY["files"][path]
    s = load_snapshot(str(TESTS.parent / path))
    p = tmp_path / "again.json"
    s.save(str(p))
    assert p.read_text(encoding="utf-8") == g["saved_again"]
    if g["same_bytes"]:
        assert same_bytes(p, TESTS.parent / path)


@pytest.mark.parametrize("pair", sorted(H.TODAY["compare"]))
def test_stays_compare_of_0_3_0_files(pair: str) -> None:
    # 6.3: compare of two files of 0.3.0, byte for byte (X178 [PF102]: tests/pair2_golden/files/iosxe-v1-x178.json
    # differs from iosxe-v1.json in an interface state and a route); nxos, asa, junos pairs too
    a, b = pair.split(" ")
    g = H.TODAY["compare"][pair]["result"]
    x = compare(load_snapshot(str(TESTS.parent / a)), load_snapshot(str(TESTS.parent / b)))
    assert str(x) == g["str"]
    assert bool(x) == g["bool"]
    assert H.rows(x.routes_removed) == g["routes_removed"] and H.rows(x.routes_added) == g["routes_added"]


def test_stays_X178_holds_an_interface_change() -> None:
    # X178: "PF102 is caught here only because the two files hold an interface change"
    g = H.TODAY["compare"]["tests/pair2_golden/files/iosxe-v1.json tests/pair2_golden/files/iosxe-v1-x178.json"]
    assert "\n  ~ Loopback0: 192.0.2.101 up/up, now 192.0.2.111 up/up" in g["result"]["str"]
    assert "\n  - S 0.0.0.0/0 via 192.0.2.2" in g["result"]["str"]


def test_stays_version_2_file_with_empty_vrfs(tmp_path: Path) -> None:
    # 90.48 / F-B8: today's sentence for a version 2 file with "vrfs": {}
    j = json.loads((FILES / "iosxe-v2.json").read_text(encoding="utf-8"))
    j["vrfs"] = {}
    p = tmp_path / "f.json"
    p.write_text(json.dumps(j, indent=1), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        load_snapshot(str(p))
    assert str(e.value) == H.TODAY["loader"]["version 2 with vrfs {}"]["raises"][1].replace("<ANSWERS>\\damaged.json",
                                                                                             str(p))


# ==================================================================================================
# NEW: an IOS or IOS-XE snapshot, all read (X163)
# ==================================================================================================

@pytest.mark.parametrize("name", ["lab", "lab ios"])
def test_X163_all_read(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                       tmp_path: Path, name: str) -> None:
    # X163, 1f-5, 1f-6, 1f-8, 1e-5: the commands in the order of 1f-5, six record rows; families (4, 6); version 3
    # with "families": [4, 6] right after "platform"; load_snapshot gives an equal snapshot; interface rows with
    # ipv6_address last; neighbour rows with mgmt_addresses last; nothing on standard error
    s, folder = take(root, name, monkeypatch)
    g = H.gold(name, root)
    assert H.commands() == V0 + V6_CMDS
    assert s.families == (4, 6) and type(s.families) is tuple and s.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    check_ipv4_part(s, g)
    assert all(not H.is6(r) for r in s.routes[:len(g["result"]["routes"])])
    six = s.routes[len(g["result"]["routes"]):]
    assert six and all(H.is6(r) for r in six)  # the IPv6 rows after the IPv4 ones
    assert [r.columns[-1] for r in s.interfaces] == ["ipv6_address"] * len(s.interfaces)
    assert [r.columns[-1] for r in s.neighbors] == ["mgmt_addresses"] * 3
    assert [r["mgmt_addresses"] for r in s.neighbors] == LAB_MGMT
    keys = saved_keys(s, tmp_path)
    assert [k for k, _ in keys] == v3_keys([4, 6], False, False)
    assert dict(keys)["version"] == 3 and dict(keys)["families"] == [4, 6]
    back = load_snapshot(str(tmp_path / "s.json"))
    assert back == s and back.families == (4, 6) and back.ipv6_unread == ""
    # routes(s): the families of the snapshot (1f-10); its IPv6 routes are those routes(d) reads of the same answer
    t = routes(s)
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert [H.route(r) for r in t.ipv6] == [H.route(r) for r in routes(H.dev(name)).ipv6]


def test_X163_vrfs_all_read(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                            tmp_path: Path) -> None:
    # 1f-5: the IPv6 parts after every IPv4 part: the global table, the interfaces, then each vrf in list order;
    # 1f-6: s.vrf_routes[X] its IPv4 rows then its IPv6 rows
    s, folder = take(root, "lab BLUE RED", monkeypatch)
    g = H.gold("lab BLUE RED", root)
    assert H.commands() == (["show ip route", "show ip route vrf BLUE", "show ip route vrf RED"] + V0[1:] + V6_CMDS
                            + ["show ipv6 route vrf BLUE", "show ipv6 route vrf RED"])
    assert s.families == (4, 6) and capsys.readouterr().err == ""
    check_ipv4_part(s, g)
    for x in ("BLUE", "RED"):
        n4 = len(g["result"]["vrf_routes"][x])
        assert s.vrf_routes[x][n4:] and all(H.is6(r) for r in s.vrf_routes[x][n4:])
        assert [H.route(r) for r in routes(s, vrf=x)] == [H.route(r) for r in routes(H.dev("lab BLUE RED"), vrf=x)]
    assert [k for k, _ in saved_keys(s, tmp_path)] == v3_keys([4, 6], False, True)
    assert load_snapshot(str(tmp_path / "s.json")) == s


def test_X163_vrf_with_no_ipv6_table(root: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-5: "An IPv6 VRF answer is read as 1b-6 (V15 gives no row)": RED has no IPv6 table, the side is read whole
    s, _ = take(root, "lab BLUE RED, RED has no IPv6 table", monkeypatch)
    g = H.gold("lab BLUE RED, RED has no IPv6 table", root)
    assert s.families == (4, 6) and s.ipv6_unread == "" and capsys.readouterr().err == ""
    assert H.rows(s.vrf_routes["RED"]) == g["result"]["vrf_routes"]["RED"]
    assert H.commands()[-1] == "show ipv6 route vrf RED"


# ==================================================================================================
# NEW: an IOS snapshot whose IPv6 side is not read (X164 to X167, X185)
# ==================================================================================================

def test_X164_ipv6_routes_refused(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                  tmp_path: Path) -> None:
    # X164 [PF59, PF60, PF103, PF110]: version 3, [4], ipv6_unread U6, M35 once, show ipv6 interface brief not sent,
    # no IPv6 row, no ipv6_address column; mgmt_addresses the IPv4 addresses only, mgmt_address as 0.3.0 (P4, D67);
    # reloaded equal
    s, _ = take(root, "lab IPv6 routes refused", monkeypatch)
    g = H.gold("lab IPv6 routes refused", root)
    assert H.commands() == V0 + ["show ipv6 route"]
    check_ipv6_not_read(s, g, U6_ROUTES, capsys.readouterr().err)
    assert [r["mgmt_addresses"] for r in s.neighbors] == LAB_MGMT4
    keys = saved_keys(s, tmp_path)
    assert [k for k, _ in keys] == v3_keys([4], True, False)
    assert dict(keys)["families"] == [4] and dict(keys)["ipv6_unread"] == U6_ROUTES and dict(keys)["version"] == 3
    back = load_snapshot(str(tmp_path / "s.json"))
    assert back == s and back.families == (4,) and back.ipv6_unread == U6_ROUTES
    t = routes(s)  # 1f-10: the families and the reason of the snapshot, origin snapshot (M19 of 91.2)
    assert t.families == (4,) and t.ipv6_unread == U6_ROUTES
    with pytest.raises(ValueError) as e:
        t.lookup(A6)
    assert str(e.value) == m19(U6_ROUTES)


def test_X164_with_a_vrf(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-5: the first part not read ends the IPv6 reads: the vrf's IPv6 command is not sent
    s, _ = take(root, "lab IPv6 routes refused BLUE", monkeypatch)
    g = H.gold("lab IPv6 routes refused BLUE", root)
    assert H.commands() == ["show ip route", "show ip route vrf BLUE"] + V0[1:] + ["show ipv6 route"]
    check_ipv6_not_read(s, g, U6_ROUTES, capsys.readouterr().err)


def test_X165_global_read_interfaces_not_read(root: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    # X165 [PF58, PF108]: the global IPv6 table read and the interface list not read (U14), vrfs=["BLUE"]: no IPv6
    # route row kept; show ipv6 route vrf BLUE not sent
    s, folder = take(root, "lab IPv6 list U14 BLUE", monkeypatch)
    g = H.gold("lab IPv6 list U14 BLUE", root)
    assert H.commands() == ["show ip route", "show ip route vrf BLUE"] + V0[1:] + V6_CMDS
    why = H.u14(folder, 5, "    2001:DB8:0:A::1, subnet is 2001:DB8:0:A::/64", 0)
    check_ipv6_not_read(s, g, why, capsys.readouterr().err)


def test_X166_first_vrf_not_read(root: Path, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    # X166 [PF59, PF103]: vrfs=["BLUE", "RED"], the IPv6 table of BLUE not read: RED's IPv6 command not sent;
    # s.vrf_routes["BLUE"] and ["RED"] IPv4 only; M35 once, no M33 line
    s, _ = take(root, "lab BLUE RED, BLUE IPv6 refused", monkeypatch)
    g = H.gold("lab BLUE RED, BLUE IPv6 refused", root)
    assert H.commands() == (["show ip route", "show ip route vrf BLUE", "show ip route vrf RED"] + V0[1:] + V6_CMDS
                            + ["show ipv6 route vrf BLUE"])
    check_ipv6_not_read(s, g, H.u6_refused("show ipv6 route vrf BLUE"), capsys.readouterr().err)


@pytest.mark.parametrize("name", ["vrfg R1", "vrfg R1 BLUE", "vrfg R2 ios"])
def test_X167_a_0_3_0_replay_folder(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                    name: str) -> None:
    # X167 [PF110], 6.3 Replay: under a 0.3.0 replay folder the first IPv6 file (show ipv6 route) is missing: U8, not
    # sent, no record row, M35; the IPv4 snapshot of 0.3.0, version 3 [4]; mgmt_addresses IPv4 only
    s, folder = take(root, name, monkeypatch)
    g = H.gold(name, root)
    assert H.record() == g["record"]
    d = A.SETS[name]["device"]
    check_ipv6_not_read(s, g, H.u8(folder, d, "show ipv6 route"), capsys.readouterr().err, d)
    for r in s.neighbors:  # the IPv4 addresses of the entry, the one 0.3.0 gave among them
        assert r.columns[-1] == "mgmt_addresses"
        assert all(IP(a).version == 4 for a in r["mgmt_addresses"].split())
        assert not r["mgmt_address"] or r["mgmt_address"] in r["mgmt_addresses"].split()


def test_X185_interface_list_file_missing_U8a(root: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    # X185: a replay folder with show_ipv6_route.txt and no show_ipv6_interface_brief.txt: U8a, [4], M35 once,
    # no IPv6 row; the list not sent (no record row)
    s, folder = take(root, "lab no IPv6 list file", monkeypatch)
    g = H.gold("lab no IPv6 list file", root)
    assert H.commands() == V0 + ["show ipv6 route"]
    check_ipv6_not_read(s, g, H.u8a(folder, "R1"), capsys.readouterr().err)


def test_G8_interface_list_that_cannot_be_opened_is_U6(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-5: "G8 applies to each IPv6 read (an Exception of the read gives U6 with the error added)"; a folder in place
    # of the saved file cannot be opened (91.7 B12 for the routes); the type and words are the system's
    folder = H.place(root, "lab", monkeypatch, {A.slug(A.V6): None})
    (folder / "R1" / A.slug(A.V6)).mkdir()
    s = snapshot(H.dev("lab"))
    assert s.families == (4,)
    assert s.ipv6_unread.startswith(f"reading '{A.V6}' failed: ") and not s.ipv6_unread.endswith(".")
    assert capsys.readouterr().err.splitlines() == [H.m35("R1", s.ipv6_unread)]


# ==================================================================================================
# NEW: Junos (X168, X186, X190, X191)
# ==================================================================================================

def test_X168_junos_of_the_real_answers(root: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    # X168, 12.2 item 13: a 0.3.0 replay folder (tests/vrf_golden/answers/sw1, the answers of F-B17 and F-B18):
    # (4, 6), two IPv6 routes, ipv6_address on the logical rows, "" on the physical ones; no new command; nothing on
    # standard error; version 3
    s, _ = take(root, "j", monkeypatch)
    g = H.gold("j", root)
    assert H.record() == g["record"]
    assert s.families == (4, 6) and s.ipv6_unread == "" and capsys.readouterr().err == ""
    check_ipv4_part(s, g)
    six = s.routes[len(g["result"]["routes"]):]
    assert len(six) == 2 and all(H.is6(r) for r in six)
    assert ("fe80::5254:ff:fe12:bdfe/64 fec0::a:0:0:4/64" in [r["ipv6_address"] for r in s.interfaces])
    assert [H.route(r) for r in routes(s).ipv6] == [H.route(r) for r in routes(H.dev("j")).ipv6]
    assert dict(saved_keys(s, tmp_path))["version"] == 3


def test_junos_with_a_vrf_under_a_0_3_0_folder(root: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    # 12.2 item 13, 6.3 Replay: junos with vrfs under a 0.3.0 replay folder: U8 on the first X.inet6.0, (4,), one M35
    # line, no IPv6 value kept (the global and interface parts were read, and are dropped: G9)
    s, folder = take(root, "j BLUE", monkeypatch)
    g = H.gold("j BLUE", root)
    assert H.record() == g["record"]
    check_ipv6_not_read(s, g, H.u8(folder, "sw1", P1.cmd6("BLUE")), capsys.readouterr().err, "sw1")


def test_X190_junos_vrf_all_read(root: Path, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    # X190 [PF108]: after the configuration, show route active-path table BOGO-A.inet6.0 | display xml sent and read;
    # (4, 6); s.vrf_routes["BOGO-A"] IPv4 rows then IPv6 rows (read as 1c-4)
    s, _ = take(root, "j BOGO-A", monkeypatch)
    g = H.gold("j BOGO-A", root)
    assert H.record()[:len(g["record"])] == g["record"]
    assert H.commands()[len(g["record"]):] == [P1.cmd6("BOGO-A")]
    assert g["record"][-1][1] == "show configuration"
    assert s.families == (4, 6) and capsys.readouterr().err == ""
    check_ipv4_part(s, g)
    n4 = len(g["result"]["vrf_routes"]["BOGO-A"])
    assert s.vrf_routes["BOGO-A"][n4:] and all(H.is6(r) for r in s.vrf_routes["BOGO-A"][n4:])
    assert ([H.route(r) for r in routes(s, vrf="BOGO-A")]
            == [H.route(r) for r in routes(H.dev("j BOGO-A"), vrf="BOGO-A")])


def test_X190_junos_lab_instances(root: Path, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-5 with 1c-4 as amended by P7a: BOGO-A (the J2 form: no IPv6 table) and BOTH46 (three IPv6 routes), the lab
    # answers of tests/ipv6_lab/vrf6/SW1: (4, 6), BOGO-A IPv4 only, BOTH46 IPv4 then three IPv6 rows
    s, _ = take(root, "j lab BOGO-A BOTH46", monkeypatch)
    g = H.gold("j lab BOGO-A BOTH46", root)
    assert H.commands()[len(g["record"]):] == [P1.cmd6("BOGO-A"), P1.cmd6("BOTH46")]
    assert s.families == (4, 6) and capsys.readouterr().err == ""
    assert H.rows(s.vrf_routes["BOGO-A"]) == g["result"]["vrf_routes"]["BOGO-A"]
    n4 = len(g["result"]["vrf_routes"]["BOTH46"])
    assert len(s.vrf_routes["BOTH46"]) == n4 + 3


def test_X190_global_part_judged_first(root: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    # X190 [PF108]: no inet6.0 in the global answer and an inet6 value not read: ipv6_unread U12 (the global part is
    # judged first), the vrf command not sent
    s, folder = take(root, "j no inet6.0, bad inet6, BOGO-A", monkeypatch)
    g = H.gold("j no inet6.0, bad inet6, BOGO-A", root)
    assert H.record() == g["record"]
    check_ipv6_not_read(s, g, H.u12(folder), capsys.readouterr().err, "sw1")


def test_X186_interfaces_not_read_vrf_not_sent(root: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    # X186 [PF108]: vrfs=["BOGO-A"], an inet6 ifa-local 192.0.2.1/24: U17, [4], M35 once; table BOGO-A.inet6.0 not
    # sent; the record holds 0.3.0's commands only (1f-5, P3)
    s, folder = take(root, "j bad inet6 BOGO-A", monkeypatch)
    g = H.gold("j bad inet6 BOGO-A", root)
    assert H.record() == g["record"]
    iface = next(n for n, v in H.junos_ipv6(A.J_IF_V4_IN_INET6) if "192.0.2.1/24" in v.split())
    check_ipv6_not_read(s, g, H.u17(folder, iface, "192.0.2.1/24"), capsys.readouterr().err, "sw1")


def test_stays_X191_ipv4_part_fails_no_M35(root: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    # X191 [PF108]: no inet6.0 in the global answer and the configuration read fails: 0.3.0's error, word for word;
    # no M35 on standard error (1f-5: a failed IPv4 read raises as in 0.3.0 and prints no M35)
    H.place(root, "j no inet6.0, configuration not read", monkeypatch)
    g = H.gold("j no inet6.0, configuration not read", root)
    with pytest.raises(Exception) as e:
        snapshot(H.dev("j no inet6.0, configuration not read"))
    assert [type(e.value).__name__, str(e.value)] == g["raises"]
    assert capsys.readouterr().err == g["stderr"] == ""


def test_stays_ios_ipv4_part_fails_nothing_ipv6_sent(root: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    # G10, 1f-5, 1f-6: "The IPv4 part fails as 0.3.0's": the IPv4 interface list not read: 0.3.0's error, no IPv6
    # command sent, no M35
    name = "reader v4 list not read"
    H.place(root, name, monkeypatch)
    g = H.gold(name, root)
    with pytest.raises(Exception) as e:
        snapshot(H.dev(name))
    assert [type(e.value).__name__, str(e.value)] == g["raises"]
    assert H.record() == g["record"]
    assert not any("ipv6" in c for c in H.commands())
    assert capsys.readouterr().err == g["stderr"]


# ==================================================================================================
# NEW: mgmt_addresses (1e-5, P4, D64, D67)
# ==================================================================================================

@pytest.mark.parametrize("name, read, want", [
    ("j X152", True, ["2001:db8::5 192.0.2.5"]),
    ("j X152 no inet6.0", False, ["192.0.2.5"]),
    ("j X188", True, ["192.0.2.5"]),  # P5: a text IP() cannot read is passed over
    ("j v4 then v6", True, ["192.0.2.5 2001:db8::5"]),
    ("j link-local only", True, ["fe80::5"]),
])
def test_mgmt_addresses_junos(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                              name: str, read: bool, want: list[str]) -> None:
    # 1e-5 [PF110]: the last column, each address as str() of its IP joined by one space; IPv4 only when the IPv6
    # side is not read; the row's mgmt_address stays 0.3.0's (D67, X152)
    s, _ = take(root, name, monkeypatch)
    g = H.gold(name, root)
    assert s.families == ((4, 6) if read else (4,))
    assert [r.columns[-1] for r in s.neighbors] == ["mgmt_addresses"] * len(s.neighbors)
    assert [r["mgmt_addresses"] for r in s.neighbors] == want
    assert H.without(H.rows(s.neighbors), "mgmt_addresses") == g["result"]["neighbors"]
    capsys.readouterr()


def test_mgmt_addresses_empty_when_none(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1e-5: "" when there is none: a CDP entry with no IPv4 address, IPv6 side not read
    cdp = P1.cdp(P1.cdp_entry("R3.lab.example", [P1.ip6("2001:DB8::3"), P1.ip6("FE80::3", "link-local")], None))
    s, _ = take(root, "lab IPv6 routes refused", monkeypatch, {A.slug("show cdp neighbors detail"): cdp})
    assert [r["mgmt_addresses"] for r in s.neighbors] == [""]
    s2, _ = take(root, "lab", monkeypatch, {A.slug("show cdp neighbors detail"): cdp})
    assert [r["mgmt_addresses"] for r in s2.neighbors] == ["2001:db8::3 fe80::3"]


# ==================================================================================================
# NEW: nxos, asa, aireos (X169, G12, D64)
# ==================================================================================================

@pytest.mark.parametrize("name", ["nxos", "nxos BLUE", "asa", "aireos"])
def test_X169_nxos_asa_aireos_unchanged(root: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str], tmp_path: Path, name: str) -> None:
    # X169 [PF64, PF96, PF101]: version 1 or 2, byte for byte as before the step; families None; U9 from routes(s);
    # the record holds the 0.3.0 commands only (IPv6 answers wait in the folder); no mgmt_addresses
    s, _ = take(root, name, monkeypatch)
    g = H.gold(name, root)
    assert H.record() == g["record"]
    assert s.families is None and s.ipv6_unread == ""
    assert capsys.readouterr().err == g["stderr"]
    r = g["result"]
    assert H.rows(s.routes) == r["routes"] and H.rows(s.neighbors) == r["neighbors"]
    assert H.rows(s.interfaces) == r["interfaces"]
    p = tmp_path / "s.json"
    s.save(str(p))
    # "taken" is written in the zone of the machine, as 0.3.0 did; the golden was captured in a zone of +01:00.
    # The same moment in this machine's zone, the rest byte for byte. (Added 2026-12-14 at the close of pair two:
    # on a Linux machine in UTC the four cases failed on this one value only.)
    NOW = "2026-12-14T09:00:00+01:00"  # BOGO_NOW of p2_help.setup and of the capture
    here = datetime.now().astimezone().tzinfo
    taken = datetime.fromisoformat(NOW).astimezone(here).isoformat()
    want = r["file"]
    assert want.count(f'"taken": "{NOW}"') == 1
    assert p.read_text(encoding="utf-8") == want.replace(f'"taken": "{NOW}"', f'"taken": "{taken}"')
    t = routes(s)
    assert t.families == (4,) and t.ipv6_unread == H.u9(A.SETS[name]["platform"])
    assert [H.route(x) for x in t] == r["routes(s)"]["routes"]


# ==================================================================================================
# NEW: files and objects (X171 to X173, X183, X192, X193, 1f-8)
# ==================================================================================================

@pytest.mark.parametrize("f, platform", [("ios-v1", "ios"), ("iosxe-v1", "iosxe"), ("iosxe-v2", "iosxe"),
                                         ("junos-v1", "junos"), ("junos-v2", "junos"), ("nxos-v1", "nxos"),
                                         ("nxos-v2", "nxos"), ("asa-v1", "asa"), ("aireos-v1", "aireos")])
def test_X171_old_files(f: str, platform: str) -> None:
    # X171 [PF65], 1f-9, 1f-10, D65: a version 1 or 2 file: families None, ipv6_unread ""; routes(s) (4,) with U15b,
    # or U9 on a platform with no IPv6 reader; U10 no longer given
    s = load_snapshot(str(FILES / f"{f}.json"))
    assert s.platform == platform
    assert s.families is None and s.ipv6_unread == ""
    t = routes(s)
    assert t.families == (4,)
    assert t.ipv6_unread == (H.u9(platform) if platform in ("nxos", "asa", "aireos") else H.U15B)


def test_X171_a_file_of_0_3_0_itself() -> None:
    s = load_snapshot(str(TESTS / "vrf_golden" / "ios-1.json"))
    assert s.families is None and routes(s).ipv6_unread == H.U15B


def v3(base: str = "iosxe-v1", families: Any = (4, 6), unread: Any = None, **more: Any) -> dict[str, Any]:
    """A version 3 file made from a file of 9371b88: "families" right after "platform", "ipv6_unread" after it."""
    j = json.loads((FILES / f"{base}.json").read_text(encoding="utf-8"))
    out: dict[str, Any] = {}
    for k, v in j.items():
        out[k] = 3 if k == "version" else v
        if k == "platform":
            if families is not None:
                out["families"] = list(families) if isinstance(families, tuple) else families
            if unread is not None:
                out["ipv6_unread"] = unread
    out.update(more)
    return out


def write(tmp: Path, j: dict[str, Any]) -> str:
    p = tmp / "f.json"
    p.write_text(json.dumps(j, indent=1), encoding="utf-8")
    return str(p)


def refused(tmp: Path, j: dict[str, Any]) -> str:
    p = write(tmp, j)
    with pytest.raises(ValueError) as e:
        load_snapshot(p)
    return str(e.value).replace(p, "{path}")


M37C = "{path} is a damaged snapshot file: 'families' is neither [4, 6] nor [4]."
M37D = "{path} is a damaged snapshot file: 'ipv6_unread' does not agree with 'families'."


def test_X172_M37a(tmp_path: Path) -> None:
    j = json.loads((FILES / "iosxe-v1.json").read_text(encoding="utf-8"))
    assert refused(tmp_path, {**j, "version": 4}) == ("{path} is a snapshot of version 4; this Bogolang reads versions "
                                                      "1, 2 and 3.")
    assert refused(tmp_path, {**j, "version": "3"}) == ("{path} is a snapshot of version '3'; this Bogolang reads "
                                                        "versions 1, 2 and 3.")
    # the order of the checks: the version first
    assert refused(tmp_path, {**v3(families=[6]), "version": 4}).startswith("{path} is a snapshot of version 4;")


def test_X172_M37b(tmp_path: Path) -> None:
    j2 = json.loads((FILES / "iosxe-v2.json").read_text(encoding="utf-8"))
    assert refused(tmp_path, {**j2, "families": [4, 6]}) == ("{path} is a damaged snapshot file: a file of version 2 "
                                                             "holds no 'families'.")
    j1 = json.loads((FILES / "iosxe-v1.json").read_text(encoding="utf-8"))
    assert refused(tmp_path, {**j1, "ipv6_unread": "why"}) == ("{path} is a damaged snapshot file: a file of version 1 "
                                                               "holds no 'ipv6_unread'.")
    # before the check of families: a version 2 file with a bad families is M37b
    assert refused(tmp_path, {**j2, "families": [6]}).endswith("a file of version 2 holds no 'families'.")


@pytest.mark.parametrize("families", [None, [6, 4], [6], [4, 6, 4], "4", [], [[4]]])
def test_X172_M37c(tmp_path: Path, families: Any) -> None:
    # M37c (also a version 3 file with no families); before the check of ipv6_unread
    assert refused(tmp_path, v3(families=families, unread="why" if families else None)) == M37C


def test_X172_M37c_READING2(tmp_path: Path) -> None:
    # READING2: [4.0, 6] is not the JSON [4, 6] (B16: families are tuples of int; M40 refuses (4.0,))
    assert refused(tmp_path, v3(families=[4.0, 6])) == M37C


@pytest.mark.parametrize("families, unread", [([4], None), ([4], ""), ([4, 6], "why")])
def test_X172_M37d(tmp_path: Path, families: list[int], unread: Any) -> None:
    assert refused(tmp_path, v3(families=families, unread=unread)) == M37D


def test_X172_version_3_with_empty_vrfs(tmp_path: Path) -> None:
    # 1f-9: the sentence _vrf_tables gives a version 2 file today (F-B8)
    assert refused(tmp_path, v3(vrfs={})) == ("{path} is a damaged snapshot file: 'vrfs' is missing, empty, or is not a "
                                              "set of tables by vrf name.")


def test_X172_version_3_of_nxos_loads(tmp_path: Path) -> None:
    # X172, 1f-9 (M37e withdrawn, P6): a version 3 file of nxos loads; one with no "vrfs" loads (1f-8: "vrfs" only
    # when vrfs were read)
    s = load_snapshot(write(tmp_path, v3("nxos-v1")))
    assert s.platform == "nxos" and s.families == (4, 6) and type(s.families) is tuple and s.ipv6_unread == ""
    s2 = load_snapshot(write(tmp_path, v3("iosxe-v1", families=[4], unread="why")))
    assert s2.families == (4,) and s2.ipv6_unread == "why"


def base_snapshot() -> Snapshot:
    return load_snapshot(str(FILES / "iosxe-v1.json"))


def build(families: Any = "-", ipv6_unread: Any = "-", platform: str = "") -> Snapshot:
    b = base_snapshot()
    kw: dict[str, Any] = {}
    if families != "-":
        kw["families"] = families
    if ipv6_unread != "-":
        kw["ipv6_unread"] = ipv6_unread
    return Snapshot(b.device, platform or b.platform, b.taken, b.routes, b.neighbors, b.interfaces, b.config,
                    b.vrf_routes, **kw)


@pytest.mark.parametrize("families, unread, words", [
    ((4,), "-", "Snapshot: families=(4,) needs ipv6_unread, the reason the IPv6 part is not there. Give it, or leave "
                "families out."),
    ((4,), "", "Snapshot: families=(4,) needs ipv6_unread, the reason the IPv6 part is not there. Give it, or leave "
               "families out."),
    ([4, 6], "-", "Snapshot: families is None, (4,) or (4, 6), not [4, 6]."),
    ((6,), "-", "Snapshot: families is None, (4,) or (4, 6), not (6,)."),
    ((4.0,), "why", "Snapshot: families is None, (4,) or (4, 6), not (4.0,)."),
    ([4], "-", "Snapshot: families is None, (4,) or (4, 6), not [4]."),  # M40 checked first
    ((4, 6), "why", "Snapshot: ipv6_unread is given only with families=(4,), not with families=(4, 6)."),
    ("-", "why", "Snapshot: ipv6_unread is given only with families=(4,), not with families=None."),
])
def test_X173_constructor(families: Any, unread: Any, words: str) -> None:
    # X173 [PF71], 1f-4: M40, M39, M41, in that order
    with pytest.raises(ValueError) as e:
        build(families, unread)
    assert str(e.value) == words


def test_X173_neither(tmp_path: Path) -> None:
    # X173, D65: with neither: save writes version 1 or 2 (here the bytes of 0.3.0's file), routes(s) U15b on ios
    s = build()
    assert s.families is None and s.ipv6_unread == ""
    p = tmp_path / "s.json"
    s.save(str(p))
    assert same_bytes(p, FILES / "iosxe-v1.json")
    assert routes(build(platform="ios")).ipv6_unread == H.U15B
    ok = build((4,), "why")
    assert ok.families == (4,) and ok.ipv6_unread == "why"


def test_X192_the_table_of_1f_8(tmp_path: Path) -> None:
    # X192 [PF64, PF65], 1f-8: version by content only
    for f in ("iosxe-v1", "iosxe-v2"):
        p = tmp_path / f"{f}.json"
        load_snapshot(str(FILES / f"{f}.json")).save(str(p))
        assert same_bytes(p, FILES / f"{f}.json")
    for f in sorted(TESTS.parent.joinpath("examples", "snapshot_compare", "before").glob("*.json")):  # 0.3.0's own
        p = tmp_path / f.name
        load_snapshot(str(f)).save(str(p))
        assert same_bytes(p, f)
    s = build((4,), "the reason", platform="ios")
    p = tmp_path / "ios.json"
    s.save(str(p))
    k = keys_of(p)
    assert [x for x, _ in k] == v3_keys([4], True, False)
    assert dict(k)["version"] == 3 and dict(k)["families"] == [4] and dict(k)["ipv6_unread"] == "the reason"
    n = build((4, 6), platform="nxos")
    p2 = tmp_path / "nxos.json"
    n.save(str(p2))
    assert dict(keys_of(p2))["version"] == 3 and [x for x, _ in keys_of(p2)] == v3_keys([4, 6], False, False)
    back = load_snapshot(str(p2))
    assert back == n and back.families == (4, 6)
    t = routes(back)
    assert t.families == (4, 6) and t.ipv6_unread == ""


def test_1f_8_keys_with_vrfs(tmp_path: Path) -> None:
    # 1f-8: the keys of version 2 in their order, "vrfs" only when vrfs were read
    b = load_snapshot(str(FILES / "iosxe-v2.json"))
    s = Snapshot(b.device, b.platform, b.taken, b.routes, b.neighbors, b.interfaces, b.config, b.vrf_routes,
                 families=(4,), ipv6_unread="why")
    assert [k for k, _ in saved_keys(s, tmp_path)] == v3_keys([4], True, True)


def test_X193_pickled_by_9371b88() -> None:
    # X193 [PF104], G13: a Snapshot and a SnapshotDiff pickled with the classes of 9371b88
    s = pickle.loads((GOLDEN / "snapshot_9371b88.pickle").read_bytes())
    assert s.families is None and s.ipv6_unread == ""
    d = pickle.loads((GOLDEN / "snapshot_diff_9371b88.pickle").read_bytes())
    assert d.ipv6_not_read_before == "" and d.ipv6_not_read_after == ""
    assert routes(s).ipv6_unread == H.U15B
    assert str(compare(s, s)) == "No difference."


IPV6_ROW = {"vrf": "V6", "protocol": "S", "type": "", "network": "2001:DB8:B1::", "prefix_length": "48",
            "distance": "1", "metric": "0", "nexthop_ip": "2001:DB8:0:B100::2", "nexthop_vrf": "", "nexthop_if": "",
            "uptime": "", "nexthop_type": ""}


def test_X183_room_for_1f_b(tmp_path: Path) -> None:
    # X183, 1f-14: a version 3 file whose vrf table holds IPv6 rows only, and one whose vrf table is empty: both
    # load; routes(s, vrf=X) gives the rows; compare treats them as any table
    j = v3("iosxe-v2")
    j["vrfs"] = {**j["vrfs"], "V6": [IPV6_ROW], "E": []}
    a = load_snapshot(write(tmp_path, j))
    assert a.vrfs[-2:] == ["V6", "E"]
    t = routes(a, vrf="V6")
    assert [str(r.net) for r in t] == ["2001:db8:b1::/48"] and t.families == (4, 6)
    assert len(routes(a, vrf="E")) == 0
    j2 = copy.deepcopy(j)
    j2["vrfs"]["V6"] = []
    p2 = tmp_path / "g.json"
    p2.write_text(json.dumps(j2, indent=1), encoding="utf-8")
    x = compare(a, load_snapshot(str(p2)))
    assert str(x) == "Routes\n  - S 2001:DB8:B1::/48 via 2001:DB8:0:B100::2 (vrf V6)"
    assert bool(x)


# ==================================================================================================
# NEW: compare (X174 to X177, 1f-11 to 1f-13)
# ==================================================================================================

@pytest.fixture
def sides(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """R: the lab snapshot read whole; N: the lab snapshot with show ipv6 route refused; O: the file 9371b88 wrote
    of the lab snapshot (version 1). The same device and the same IPv4 content."""
    r, _ = take(root, "lab", monkeypatch)
    n, _ = take(root, "lab IPv6 routes refused", monkeypatch)
    capsys.readouterr()
    return {"R": r, "N": n, "O": load_snapshot(str(FILES / "iosxe-v1.json"))}


REASON = {"N": U6_ROUTES, "O": H.U15B}  # READING4: the reason of an O side is the one routes(s) gives (D65)


@pytest.mark.parametrize("before", ["R", "N", "O"])
@pytest.mark.parametrize("after", ["R", "N", "O"])
def test_X174_nine_cells(sides: dict[str, Any], before: str, after: str) -> None:
    # X174 [PF67, PF68], 1f-12, M36: the section IPv6 printed only when exactly one side read IPv6; bool true then
    x = compare(sides[before], sides[after])
    if before == "R" and after != "R":
        want, flag = f"IPv6\n  not read after: {REASON[after]}", True
    elif after == "R" and before != "R":
        want, flag = f"IPv6\n  not read before: {REASON[before]}", True
    else:
        want, flag = "No difference.", False
    assert str(x) == want
    assert bool(x) is flag
    assert isinstance(x, SnapshotDiff)
    if before != "O":
        assert x.ipv6_not_read_before == REASON.get(before, "")
    if after != "O":
        assert x.ipv6_not_read_after == REASON.get(after, "")


@pytest.mark.parametrize("before, after", [("O", "R"), ("R", "O"), ("O", "N"), ("O", "O")])
def test_X174_reason_of_an_old_side_READING4(sides: dict[str, Any], before: str, after: str) -> None:
    # READING4: 1f-12 says "the reason of a side not read, else ''"; an O side holds no ipv6_unread, so its reason is
    # taken as the one routes(s) gives for it (U15b; U9 on nxos, asa, aireos), as D65 and R-Q18 give one text for a
    # snapshot that holds no IPv6 part
    x = compare(sides[before], sides[after])
    assert x.ipv6_not_read_before == REASON.get(before, "")
    assert x.ipv6_not_read_after == REASON.get(after, "")


def test_stays_X174_O_O_is_0_3_0(sides: dict[str, Any]) -> None:
    # cell O/O: "no section; as 0.3.0, byte for byte"
    g = H.TODAY["compare"]["tests/pair2_golden/files/iosxe-v1.json tests/pair2_golden/files/iosxe-v1.json"]["result"]
    x = compare(sides["O"], sides["O"])
    assert str(x) == g["str"] == "No difference." and bool(x) is False


def test_X175_both_read(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X175 [PF109], 1f-11, 1f-13: R and R, one IPv6 route gone, one IPv6 address changed (and one added to an
    # unassigned interface: {A6} the word none), one interface added and one removed: the - route line, the ~ lines
    # of 1f-13, the + and - interface lines byte for byte as 0.3.0 writes them
    a, _ = take(root, "lab", monkeypatch)
    b, _ = take(root, "lab after X175", monkeypatch)
    capsys.readouterr()
    assert a.families == b.families == (4, 6)
    x = compare(a, b)
    assert x.routes_added == [] and len(x.routes_removed) == 1
    gone = x.routes_removed[0]
    assert Net(f"{gone['network']}/{gone['prefix_length']}") == Net("2001:db8:dead::/48")
    assert str(x) == ("Routes\n"
                      f"  - S {gone['network']}/48 via Null0\n"
                      "Interfaces\n"
                      "  + Loopback7 192.0.2.107 up/up\n"
                      "  - Loopback3 192.0.2.103 administratively down/down\n"
                      "  ~ Ethernet0/0: 203.0.113.100 up/up ipv6 none, now 203.0.113.100 up/up ipv6 FE80::5 2001:DB8::5\n"
                      "  ~ Ethernet0/2: 192.0.2.5 up/up ipv6 FE80::1 2001:DB8:0:B::1, now 192.0.2.5 up/up ipv6 FE80::1 "
                      "2001:DB8:0:B::9")
    assert bool(x) and x.ipv6_not_read_before == "" and x.ipv6_not_read_after == ""
    assert len(x.interfaces_changed) == 2


def test_X176_N_and_N(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X176 [PF67]: N and N of a device whose IPv6 answer is refused both times, nothing else changed: No difference.,
    # bool false, both reasons in the attributes
    a, _ = take(root, "lab IPv6 routes refused", monkeypatch)
    b, _ = take(root, "lab IPv6 routes refused", monkeypatch)
    capsys.readouterr()
    x = compare(a, b)
    assert str(x) == "No difference." and bool(x) is False
    assert x.ipv6_not_read_before == U6_ROUTES and x.ipv6_not_read_after == U6_ROUTES


def test_X177_R_before_N_after(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X177 [PF66], 1f-11: R before, N after, same IPv4: section not read after, no IPv6 route in routes_removed
    a, _ = take(root, "lab", monkeypatch)
    b, _ = take(root, "lab IPv6 routes refused", monkeypatch)
    capsys.readouterr()
    x = compare(a, b)
    assert x.routes_removed == [] and x.routes_added == [] and x.interfaces_changed == []
    assert str(x) == f"IPv6\n  not read after: {U6_ROUTES}"


def test_X177_vrfs_section_order_and_the_old_tilde_line(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-12: the section IPv6 after VRFs; 1f-13 [PF102]: when IPv6 is not compared, today's ~ line byte for byte
    a, _ = take(root, "lab BLUE", monkeypatch)
    b, _ = take(root, "lab Loopback0 changed, IPv6 refused", monkeypatch)
    capsys.readouterr()
    x = compare(a, b)
    assert str(x) == ("VRFs\n  BLUE: read before only, its routes are not compared\n"
                      f"IPv6\n  not read after: {U6_ROUTES}\n"
                      "Interfaces\n  ~ Loopback0: 192.0.2.101 up/up, now 192.0.2.111 up/up")
    assert x.routes_removed == []


def test_X177_vrf_ipv6_rows_left_out(root: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-11: the IPv6 rows of each vrf of the side that has them are left out too
    a, _ = take(root, "lab BLUE", monkeypatch)
    b, _ = take(root, "lab BLUE IPv6 refused", monkeypatch)
    capsys.readouterr()
    assert any(H.is6(r) for r in a.vrf_routes["BLUE"])
    x = compare(a, b)
    assert x.routes_removed == [] and x.routes_added == []
    assert str(x) == f"IPv6\n  not read after: {U6_ROUTES}"


def test_stays_X178_O_and_N_keep_the_old_tilde_line(root: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-13 [PF102]: cell O/N, an interface change: today's line, no section
    b, _ = take(root, "lab Loopback0 changed, IPv6 refused", monkeypatch)
    capsys.readouterr()
    x = compare(load_snapshot(str(FILES / "iosxe-v1.json")), b)
    assert str(x) == "Interfaces\n  ~ Loopback0: 192.0.2.101 up/up, now 192.0.2.111 up/up"


def test_snapshot_diff_keyword_defaults() -> None:
    # 1f-12, G13: the two attributes are keyword arguments with defaults "" (a 0.3.0 program builds one without them)
    b = base_snapshot()
    x = compare(b, b)
    d = SnapshotDiff([], [], [], [], [], [], [], x.config)
    assert d.ipv6_not_read_before == "" and d.ipv6_not_read_after == "" and not d
    d2 = SnapshotDiff([], [], [], [], [], [], [], x.config, ipv6_not_read_after="why")
    assert d2.ipv6_not_read_after == "why"


# ==================================================================================================
# MOVED here from tests/test_ipv6_interfaces_independent.py at the merge, 2026-12-14 (orchestrator's ruling B4,
# reversible by the owner): these tests read the IPv6 list through snapshot(), which step 1f-a builds; the commit
# of 1d-b comes first and must pass alone. Moved unchanged; the two tests that pass on a 1d-b-only tree stay there.
# ==================================================================================================

LAB_R1 = [("Ethernet0/0", ""), ("Ethernet0/1", "FE80::A8BB:CCFF:FE00:110 2001:DB8:0:A::1"),
          ("Ethernet0/1.100", "FE80::AAAA:BBBB:CCCC:1 2001:DB8:0:B100::1"), ("Ethernet0/2", "FE80::1 2001:DB8:0:B::1"),
          ("Ethernet0/3", "FE80::A8BB:CCFF:FE00:130 2001:DB8:0:100:A8BB:CCFF:FE00:130"),
          ("Loopback0", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FE::1 2001:DB8:0:FF::1"),
          ("Loopback2", "FE80::A8BB:CCFF:FE00:100"), ("Loopback3", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FD::1")]
LAB_R2 = [("Ethernet0/0", ""), ("Ethernet0/1", "FE80::A8BB:CCFF:FE00:210 2001:DB8:0:A::2"),
          ("Ethernet0/1.100", "FE80::AAAA:BBBB:CCCC:2 2001:DB8:0:B100::2"), ("Ethernet0/2", "FE80::2 2001:DB8:0:B::2"),
          ("Ethernet0/3", "FE80::A8BB:CCFF:FE00:230 2001:DB8:0:100::2"),
          ("Loopback0", "FE80::A8BB:CCFF:FE00:200 2001:DB8:0:FF::2"),
          ("Loopback1", "FE80::A8BB:CCFF:FE00:200 2001:DB8:0:F2::1"),
          ("Loopback5", "FE80::A8BB:CCFF:FE00:200 2001:DB8:E1::1"), ("Loopback20", "")]
# V19a, the table of its X135: the copied file tests/ipv6_lab/vrf6/R1/show_ipv6_interface_brief.txt
V19A_FILE = TESTS / "ipv6_lab" / "vrf6" / "R1" / "show_ipv6_interface_brief.txt"
V19A_ROWS = [("Ethernet0/0", ""), ("Ethernet0/1", "FE80::A8BB:CCFF:FE00:110 2001:DB8:0:A::1"),
             ("Ethernet0/1.100", "FE80::AAAA:BBBB:CCCC:1 2001:DB8:0:B100::1"), ("Ethernet0/2", "FE80::1 2001:DB8:0:B::1"),
             ("Ethernet0/3", "FE80::A8BB:CCFF:FE00:130 2001:DB8:0:100:A8BB:CCFF:FE00:130"),
             ("Loopback0", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FE::1 2001:DB8:0:FF::1"),
             ("Loopback2", "FE80::A8BB:CCFF:FE00:100"), ("Loopback3", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FD::1"),
             ("Loopback61", "FE80::A8BB:CCFF:FE00:100 2001:DB8:61::1"), ("Tunnel61", "FE80::A8BB:CCFF:FE00:100")]


def check_read(root: Path, name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
               expect: list[str], err: list[str] | None = None) -> object:
    """4.2 Rows and The merge: each IPv4 row of 0.3.0, in its order and with every value, gets ipv6_address as its
    last column; families (4, 6); nothing on standard error but the M9 lines given."""
    s, folder = take(root, name, monkeypatch)
    g = H.gold(name, root)["result"]
    got = H.rows(s.interfaces)  # type: ignore[attr-defined]
    assert [r[-1][0] for r in got] == ["ipv6_address"] * len(got)
    assert H.without(got, "ipv6_address") == g["interfaces"]
    assert [r[-1][1] for r in got] == expect
    assert s.families == (4, 6) and s.ipv6_unread == ""  # type: ignore[attr-defined]
    assert capsys.readouterr().err.splitlines() == (err or [])
    return s


def check_not_read(root: Path, name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                   reason: object, err_before: list[str] | None = None) -> object:
    """4.2 "IPv6 not read" (D35, G9, 1f-6): the rows of 0.3.0, no ipv6_address column; families (4,), the reason,
    one M35 line. reason: the text, or a function of the replay folder that gives it."""
    s, folder = take(root, name, monkeypatch)
    why = reason(folder) if callable(reason) else reason
    g = H.gold(name, root)["result"]
    assert H.rows(s.interfaces) == g["interfaces"]  # type: ignore[attr-defined]
    assert s.families == (4,) and s.ipv6_unread == why  # type: ignore[attr-defined]
    assert capsys.readouterr().err.splitlines() == (err_before or []) + [H.m35("R1", why)]
    return s


# ==================================================================================================
# NEW: the reader and the merge on lab forms (X131, X132)
# ==================================================================================================

def test_X131_lab_form_of_R1(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X131 [PF63]: eight interfaces, unassigned, link-local then globals, an administratively down one, a
    # sub-interface in a vrf: read; ipv6_address the last column, capitals as printed, joined by one space;
    # Loopback2 only its link-local address; unassigned rows ""
    s = check_read(root, "lab", monkeypatch, capsys, [v for _, v in LAB_R1])
    assert [r["interface"] for r in s.interfaces] == [n for n, _ in LAB_R1]  # type: ignore[attr-defined]


def test_X131_lab_lists_of_R2(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X131 on the lists of R2 (its first interface administratively down and unassigned; Loopback20 unassigned)
    check_read(root, "reader R2 lists", monkeypatch, capsys, [v for _, v in LAB_R2])


def test_X131_made_up_lists(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    check_read(root, "reader ok", monkeypatch, capsys, A.N6_EXPECT)


def test_merge_keeps_the_ipv4_order(root: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    # The merge: "The IPv4 rows keep their order and every value", whatever the order of the IPv6 list
    check_read(root, "reader ok order", monkeypatch, capsys, A.N6_EXPECT)


def test_X132_device_look_shape(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X132 [PF63]: all unassigned (made up): every ipv6_address ""
    check_read(root, "reader looks", monkeypatch, capsys, ["", "", "", ""])


def test_ipv6_address_is_never_the_word_unassigned(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # PF63 again, in plain words: no value holds the word
    s, _ = take(root, "lab", monkeypatch)
    assert all("unassigned" not in r["ipv6_address"].lower() for r in s.interfaces)  # type: ignore[attr-defined]


# ==================================================================================================
# NEW: the merge by Intf (X133, D44, D56)
# ==================================================================================================

def test_X133_short_names_in_the_ipv6_list(root: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    # X133 [PF61]: IPv6 list Te1/0/1 and Et0/1.100, IPv4 list TenGigabitEthernet1/0/1 and Ethernet0/1.100: one row
    # each, named as the IPv4 list names it
    s = check_read(root, "reader te", monkeypatch, capsys, ["FE80::17 2001:DB8:17::1", "FE80::9"])
    assert [r["interface"] for r in s.interfaces] == ["TenGigabitEthernet1/0/1", "Ethernet0/1.100"]  # type: ignore


def test_X133_long_name_in_the_ipv6_list(root: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    # D56 the other way round: IPv4 Te1/0/1, IPv6 TenGigabitEthernet1/0/1
    check_read(root, "reader te reverse", monkeypatch, capsys, ["FE80::17"])


# ==================================================================================================
# NEW: U16, an interface in one list only (X134, D54)
# ==================================================================================================

@pytest.mark.parametrize("case, iface, six_first", [
    ("u16 v4 first", "Loopback9", False),  # both lists hold one the other lacks: the IPv4 one is named
    ("u16 v6 only", "Tunnel1", True),  # the lists equal but for Tunnel1 in the IPv6 list
    ("u16 two v4 rows", "TenGigabitEthernet1/0/1", False),  # two IPv4 rows match one IPv6 row: the second is named
    ("u16 first in v4 order", "Loopback8", False),
    ("u16 first in v6 order", "Tunnel2", True),
])
def test_X134_U16(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str,
                  iface: str, six_first: bool) -> None:
    # X134 [PF62, PF60]: U16, the IPv6 side not read, no column; U16 has no replay tail (section 8)
    check_not_read(root, f"reader {case}", monkeypatch, capsys, H.u16(iface, six_first))


# ==================================================================================================
# NEW: U14 (X135, X137, X184, V17 to V22)
# ==================================================================================================

@pytest.mark.parametrize("case", sorted(k for k in A.U14_AT if "no-break" not in k))
def test_X135_u14(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: str) -> None:
    # X135, X137, X184 [PF94, PF95, PF111, PF60]: the first failing line in answer order, with MORE (", and K more",
    # 91.4 T6.1), and the replay tail (section 8)
    if case == "u14 down/down":  # 2026-12-15, V19b (ruled by the orchestrator, reversible by the owner): now read
        check_read(root, f"reader {case}", monkeypatch, capsys, A.N6_EXPECT)
        return
    n, line, more = A.U14_AT[case]
    check_not_read(root, f"reader {case}", monkeypatch, capsys, lambda f: H.u14(f, n, line, more))


@pytest.mark.parametrize("case", sorted(k for k in A.U14_AT if "no-break" in k))
def test_X135_u14_no_break_space_READING7(root: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str], case: str) -> None:
    # V17 "Blank (spaces and tabs only, B15)" and B10 (every pattern ASCII): a line of a no-break space, and a
    # no-break space after the state, are not read: U14 on that line.
    # READING7: {line} is "a line as written"; 1b quotes a line with its trailing spaces cut (rstrip), which also
    # cuts a no-break space. Both forms are taken here; the line number and the rest of the words are pinned.
    n, line, more = A.U14_AT[case]
    s, folder = take(root, f"reader {case}", monkeypatch)
    assert s.families == (4,)  # type: ignore[attr-defined]
    assert s.ipv6_unread in (H.u14(folder, n, line, more), H.u14(folder, n, line.rstrip(), more))  # type: ignore
    assert "ipv6_address" not in s.interfaces[0].columns  # type: ignore[attr-defined]
    capsys.readouterr()


@pytest.mark.parametrize("case", ["reader ok", "lab", "reader R2 lists"])
def test_X135_the_two_pairs_seen_are_read(root: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    # X135: each of [up/up] and [administratively down/down] is read (V19, P1, P11)
    s, _ = take(root, case, monkeypatch)
    text = A.files_of(case)[A.slug(A.V6)]
    assert "[up/up]" in text and "[administratively down/down]" in text
    assert s.families == (4, 6)  # type: ignore[attr-defined]


def test_X137_name_of_23_characters_one_space(root: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    # X137: a name of 23 characters, one space, then its bracket: read (V19). With no space: U14 (in test_X135_u14)
    s = check_read(root, "reader 23 one space", monkeypatch, capsys, ["FE80::23"])
    assert s.interfaces[0]["interface"] == "GigabitEthernet1/0/1.23"  # type: ignore[attr-defined]


def test_X184_V18_lines_before_the_first_interface(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    # X184, V18: Load for ... and Time source is ... before the first interface line: read
    check_read(root, "reader load and time before", monkeypatch, capsys, A.N6_EXPECT)


def test_X184_blank_and_log_lines_inside_an_interface(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    # X184, V17, V22: a blank line (and one of a space and a tab), and a log line, between an interface line and its
    # address lines: passed over, the addresses belong to that interface; the log line is M9 (line 3)
    check_read(root, "reader blank and log inside an interface", monkeypatch, capsys, A.N6_EXPECT,
               [H.m9("R1", A.V6, 3, A.LOG)])


def test_X136_log_line_among_the_interfaces(root: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    # X136, V22: a log line among the interfaces: M9, read
    check_read(root, "reader log line among the interfaces", monkeypatch, capsys, A.N6_EXPECT,
               [H.m9("R1", A.V6, 4, A.LOG)])


# ==================================================================================================
# NEW: U15 and U6 (X136)
# ==================================================================================================

def test_X136_empty_answer_U15_second_form(root: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    check_not_read(root, "reader u15 empty", monkeypatch, capsys, lambda f: H.u15_empty(f))


def test_X136_load_and_time_only_U15_first_form(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    # U15 first form, quoting the first line that is not blank
    check_not_read(root, "reader u15 load and time only", monkeypatch, capsys, lambda f: H.u15_said(f, A.LOAD))


def test_X136_refusal_with_its_caret_U6(root: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    # X136, V22: an optional caret line, then a refusal of _refusal: U6 (no replay tail, section 8)
    check_not_read(root, "reader u6 refused", monkeypatch, capsys, H.u6_refused(A.V6))


def test_X136_refusal_after_a_log_line_U6(root: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    # V22: the log line taken out first (M9, line 1), then the caret line and the refusal: U6
    check_not_read(root, "reader u6 refused", monkeypatch, capsys, H.u6_refused(A.V6))
    capsys.readouterr()
    check_not_read(root, "reader u6 refused after a log line", monkeypatch, capsys, H.u6_refused(A.V6),
                   [H.m9("R1", A.V6, 1, A.LOG)])


def test_lab_refusal_of_vrf_blue_is_U6(root: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    # F-B20: the lab refusal of 'show ipv6 interface brief vrf BLUE', as the answer to the global command
    text = A.read(TESTS / "ipv6_lab" / "R1" / "show_ipv6_interface_brief_vrf_blue.txt")
    s, _ = take(root, "lab", monkeypatch, {A.slug(A.V6): text})
    assert s.families == (4,) and s.ipv6_unread == H.u6_refused(A.V6)  # type: ignore[attr-defined]
    capsys.readouterr()


# ==================================================================================================
# NEW: V19a (D77): [up/down] is read; [down/down] stays U14
# ==================================================================================================

def test_V19a_up_down_is_read(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # V19a: "[up/down]" read (Tunnel61, its link-local address alone)
    check_read(root, "reader up/down", monkeypatch, capsys, A.N6_EXPECT + ["FE80::A8BB:CCFF:FE00:100"])


def test_V19a_the_copied_lab_file_is_read_whole(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    # V19a, X135 as changed: tests/ipv6_lab/vrf6/R1/show_ipv6_interface_brief.txt read whole, ten rows, in order,
    # with these values. The IPv4 list of that router is not in the repository: a made-up one with the same names,
    # in the same order (Tunnel61 up/down as in raw file 10). The file is copied with step 1d-b (V19a).
    assert V19A_FILE.exists(), f"V19a: {V19A_FILE} is not in the tree (it is copied with step 1d-b)"
    text = A.read(V19A_FILE)
    assert text.splitlines()[26].startswith("Tunnel61") and "[up/down]" in text.splitlines()[26]  # its line 27
    v4 = A.v4brief(*[(n, f"192.0.2.{50 + i}" if not n.startswith("Tunnel") else "unassigned", "up",
                      "down" if n == "Tunnel61" else "up") for i, (n, _) in enumerate(V19A_ROWS)])
    s, _ = take(root, "lab", monkeypatch, {A.slug(A.V4): v4, A.slug(A.V6): text})
    assert [(r["interface"], r["ipv6_address"]) for r in s.interfaces] == V19A_ROWS  # type: ignore[attr-defined]
    assert s.families == (4, 6)  # type: ignore[attr-defined]
    assert capsys.readouterr().err == ""


# ==================================================================================================
# NEW: Junos, the column ipv6_address of junosxml.interface_rows (4.2 Junos, U17)
# ==================================================================================================

def test_junos_column_on_the_real_answer(root: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    # 4.2 Junos, F-B18, X168: each logical interface the ifa-local of its inet6 family, in order, joined by one
    # space, as Junos writes them, with the length; "" for no inet6 family and for one with no address; a physical
    # row ""; the last column; ip_address unchanged
    s, folder = take(root, "j", monkeypatch)
    g = H.gold("j", root)["result"]
    got = H.rows(s.interfaces)  # type: ignore[attr-defined]
    assert H.without(got, "ipv6_address") == g["interfaces"]
    assert [r[-1][0] for r in got] == ["ipv6_address"] * len(got)
    want = H.junos_ipv6(A.files_of("j")[A.slug(A.J_IF)])
    assert [(r["interface"], r["ipv6_address"]) for r in s.interfaces] == want  # type: ignore[attr-defined]
    assert "fe80::5254:ff:fe12:bdfe/64 fec0::a:0:0:4/64" in [v for _, v in want]
    assert s.families == (4, 6) and capsys.readouterr().err == ""  # type: ignore[attr-defined]


def iface_of(text: str, value: str) -> str:
    """The logical interface whose inet6 family holds value."""
    return next(n for n, v in H.junos_ipv6(text) if value in v.split())


@pytest.mark.parametrize("name, value", [("j inet6 /129", "2001:db8::1/129"),
                                         ("j bad inet6 BOGO-A", "192.0.2.1/24")])
def test_junos_U17(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str,
                   value: str) -> None:
    # U17: a value that IfAddr does not read as version 6; the IPv6 side not read, no column, ip_address unchanged
    s, folder = take(root, name, monkeypatch)
    iface = iface_of(A.files_of(name)[A.slug(A.J_IF)], value)
    why = H.u17(folder, iface, value)
    assert s.families == (4,) and s.ipv6_unread == why  # type: ignore[attr-defined]
    assert H.rows(s.interfaces) == H.gold(name, root)["result"]["interfaces"]  # type: ignore[attr-defined]
    assert capsys.readouterr().err.splitlines() == [H.m35("sw1", why)]


def test_junos_column_left_out_when_the_global_table_is_not_read(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    # 4.2 Junos: "The column is kept only when the snapshot's IPv6 side is read (G9)"
    s, folder = take(root, "j no inet6.0", monkeypatch)
    assert s.families == (4,) and s.ipv6_unread == H.u12(folder)  # type: ignore[attr-defined]
    assert H.rows(s.interfaces) == H.gold("j no inet6.0", root)["result"]["interfaces"]  # type: ignore
    capsys.readouterr()
