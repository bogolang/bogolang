"""Independent tests of step 4b of part 4 of 0.3.0 (a VRF in a snapshot), DESIGN.md 90.48.

Written from the contract only (sections 3, 6, 7, 8, 9, 13 and 16 of 90.48), by a worker who never read
the implementation. The builder of step 4b may not edit this file: a disagreement goes to the
orchestrator with both readings.

Two kinds of test:
- COMPATIBILITY (names start with test_c): what must stay exactly as Bogolang did at commit 1af6320,
  compared against the goldens of tests/vrf_golden (never captured again). They pass before and after 4b.
- NEW BEHAVIOUR of 4b (every other test): snapshot(d, vrfs=[...]), s.vrfs, s.vrf_routes, routes(s, vrf=...)
  by the branches of section 7, compare with VRFs, the file of version 2, the loader and save. They fail
  before 4b, for the reason given in each failure.

Each test names its case number of the table of section 13. Nothing is contacted: saved answers under
BOGO_REPLAY, or a fake netmiko.ConnectHandler (the seam of tests/test_platforms.py, section 13).
The sentences expected are written out in full; only the path of a saved answer, which depends on the
temporary folder, is filled in at run time (the token {P}).

Not testable here (said so in the report): that an older Bogolang (0.2.0) refuses a file of version 2
(9.1; observed by the contract on 0.2.0, which this tree does not hold).
"""
from __future__ import annotations

import importlib
import inspect
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import keyring
import netmiko
import pytest

from bogolang import device
from bogolang.device import Config, Device, Row
from bogolang.net import IP
from bogolang.reach import Moment
from bogolang.routes import routes
from bogolang.snapshot import Snapshot, SnapshotDiff, compare, load_snapshot, snapshot

# --- what the contract leaves to the builder: one line each to change on a disagreement ------------
PRELUDE = "bogolang.prelude"      # 3.1: VrfError is a built-in name of the prelude (step 4a)
REPR_VRFS = ", {n} vrfs"           # 6.6: repr gains ", N vrfs" before the closing bracket (taken literally)
# ------------------------------------------------------------------------------------------------

# Corrected once after the build, by ruling: Row.columns is the list of column names; a value is read as row["name"].
TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "vrf_golden"

R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("10.20.30.102"), platform="ios")
N1 = Device(name="N1", ip=IP("10.20.30.5"), platform="nxos")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")
W1 = Device(name="W1", ip=IP("10.20.30.6"), platform="aireos")
J1 = Device(name="J1", ip=IP("10.20.30.7"), platform="netmiko:juniper_junos")
BY_PLATFORM = {"ios": R2, "iosxe": R1, "nxos": N1, "junos": SW1, "asa": FW1}

NAME_RULE = "'{name}' is not a vrf name: use letters, digits, '_', '-', '.' or ':'."  # 3.4
SHARED = (" Two vrf names share one saved file when they differ only by case or by signs other than a to z "
          "and 0 to 9.")  # 4.5 c
RETURNED = " snapshot() returned nothing."  # 4.5 d
TAKE_BOTH = " A name typed wrong, or a vrf removed since the list was made, is not read: take both pictures with vrfs=vrfs(d)."  # 4.5 d
# changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 6.3, 7.1, DECISION 59): JUNOS_LATER removed
NXOS_DEFAULT = ("snapshot: on nxos the vrf 'default' is the global table, which every snapshot already holds. "
                "Leave it out of vrfs.")  # 6.2
NXOS_ALL = ("snapshot: on nxos (N1) the vrf 'all' asks for the routes of every vrf in one answer. A snapshot keeps "
            "one table per vrf. Name the vrfs, or use vrfs=vrfs(d).")  # 6.2
DAMAGED_VRFS = "{p} is a damaged snapshot file: 'vrfs' is missing, empty, or is not a set of tables by vrf name."

IOS_BLUE = (GOLDEN / "answers" / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
NXOS_BLUE = (GOLDEN / "answers" / "N1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
IOS_EMPTY = """\
Routing Table: {name}
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area

Gateway of last resort is not set

"""
NXOS_NOT_FOUND = """\
IP Route Table for VRF "{name}"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

Route not found
"""


def ios_table(name: str) -> str:
    return IOS_BLUE.replace("Routing Table: BLUE", f"Routing Table: {name}")


def nxos_table(name: str) -> str:
    return NXOS_BLUE.replace('"BLUE"', f'"{name}"')


# --- helpers (the same seams as tests/test_vrf_independent.py) ----------------------------------

def slug(command: str) -> str:
    """The slug rule, by the words of section 2 (not by calling device._slug)."""
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def put(root: Path, name: str, command: str, text: str) -> Path:
    (root / name).mkdir(parents=True, exist_ok=True)
    p = root / name / f"{slug(command)}.txt"
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


def saved_path(root: Path | str, name: str, command: str) -> str:
    """4.5 c: str(Path(BOGO_REPLAY) / d.name / (slug + ".txt"))."""
    return str(Path(root) / name / (slug(command) + ".txt"))


def rows(start: int = 0) -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()[start:]]


def commands() -> list[str]:
    return [e.command for e in device.record()]


def route_list(t: Any) -> list[list[Any]]:
    return [[str(r.net), r.protocol, str(r.next_hop), r.interface, r.distance, r.metric] for r in t]


def outcome(fn: Callable[[], Any], shape: Callable[[Any], Any] = route_list) -> dict[str, Any]:
    """The shape of the goldens: result or raises, then the record rows the call added."""
    start = len(device.record())
    try:
        out: dict[str, Any] = {"result": shape(fn())}
    except Exception as e:  # noqa: BLE001
        out = {"raises": [type(e).__name__, str(e)]}
    out["record"] = rows(start)
    return out


def golden(platform: str) -> dict[str, Any]:
    return json.loads((GOLDEN / f"{platform}.json").read_text(encoding="utf-8"))


def golden_file(platform: str, n: int) -> str:
    return (GOLDEN / f"{platform}-{n}.json").read_text(encoding="utf-8")


def as_030(text: str) -> str:
    """A snapshot file of step 1f-a with what 1f-a adds taken out, written as 0.3.0 writes it: its version 1 or 2, no
    families or ipv6_unread, no IPv6 route row, no mgmt_addresses or ipv6_address column (DESIGN.md 91.10 1f-8, 1e-5,
    1d-b; added 2026-12-14)."""
    j = json.loads(text)
    # narrowed at the merge, 2026-12-14: what is taken out must be where 1f-8, 1f-6, 1e-5 and 1d-b put it, else fail
    families = j.pop("families")
    assert j["version"] == 3 and families in ([4], [4, 6])
    assert (j.pop("ipv6_unread") != "") if families == [4] else "ipv6_unread" not in j
    six = [":" in r["network"] for r in j["routes"]]
    assert six == sorted(six) and (families == [4, 6] or not any(six))  # IPv6 rows only when read, after IPv4
    j["version"] = 2 if "vrfs" in j else 1
    j["routes"] = [r for r in j["routes"] if ":" not in r["network"]]
    for key, column, added in (("neighbors", "mgmt_addresses", True), ("interfaces", "ipv6_address", families == [4, 6])):
        if added:
            assert all(list(r)[-1] == column for r in j[key]), column
            j[key] = [{k: v for k, v in r.items() if k != column} for r in j[key]]
    return json.dumps(j, indent=1, ensure_ascii=False)


_TIME = re.compile(r'^( "(?:taken|config_taken)": )".*"(,?)$', re.M)


def blank_times(text: str) -> str:
    """Section 13: the value of each line ` "taken": ...` or ` "config_taken": ...` is made ""."""
    return _TIME.sub(r'\1""\2', text)


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def vrf_error_type() -> type:
    value = getattr(importlib.import_module(PRELUDE), "VrfError", None)
    if value is None:
        pytest.fail("VrfError is not a built-in name of the prelude: step 4a is not in this tree")
    return value  # type: ignore[no-any-return]


def vrf_error(fn: Callable[[], Any]) -> BaseException:
    """Run fn, which must raise VrfError (a ValueError); say what it did instead."""
    try:
        got = fn()
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ != "VrfError":
            pytest.fail(f"expected VrfError, got {type(e).__name__}: {e}")
        assert isinstance(e, vrf_error_type()) and isinstance(e, ValueError)
        return e
    pytest.fail(f"expected VrfError, the call returned {got!r}")


def snap_vrfs(d: Device, names: Any) -> Any:
    """snapshot(d, vrfs=names), with a clear failure while the parameter does not exist (before 4b)."""
    if "vrfs" not in inspect.signature(snapshot).parameters:
        pytest.fail("snapshot() has no parameter vrfs (DESIGN.md 90.48 3.1, 6): step 4b is not built")
    return snapshot(d, vrfs=names)  # type: ignore[call-arg]


def needs_4b(s: Any) -> None:
    if not hasattr(s, "vrf_routes"):
        pytest.fail("a Snapshot has no vrf_routes (DESIGN.md 90.48 3.1, 6.6): step 4b is not built")


T = Moment(datetime(2026, 11, 17, tzinfo=timezone.utc))


def route_row(vrf: str, net: str, plen: str, hop: str, protocol: str = "S") -> Row:
    return Row({"vrf": vrf, "protocol": protocol, "type": "", "network": net, "prefix_length": plen,
                "distance": "1", "metric": "0", "nexthop_ip": hop, "nexthop_if": ""})


def hand(routes_rows: list[Row] | None = None, vrf_routes: dict[str, list[Row]] | None = None,
         name: str = "R1", platform: str = "iosxe") -> Any:
    """A Snapshot made by hand (section 13 [hand]); vrf_routes is passed by keyword, last (3.1)."""
    args = (name, platform, T, routes_rows or [], [], [], Config(R1, "", ""))
    if vrf_routes is None:
        return Snapshot(*args)
    if "vrf_routes" not in inspect.signature(Snapshot).parameters:
        pytest.fail("Snapshot() has no parameter vrf_routes (DESIGN.md 90.48 3.1): step 4b is not built")
    return Snapshot(*args, vrf_routes=vrf_routes)  # type: ignore[call-arg]


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the golden answers, in BOGO_REPLAY; the live transport fails if built."""
    folder = tmp_path / "answers"
    shutil.copytree(GOLDEN / "answers", folder)
    shutil.copytree(GOLDEN / "answers-2", tmp_path / "answers-2")
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return folder


class FakeConn:
    """A netmiko connection that answers from a table. Nothing leaves the machine."""
    answers: dict[str, str] = {}

    def __init__(self, **kw: Any) -> None:
        pass

    def enable(self) -> None:
        pass

    def send_command(self, command: str, **kw: Any) -> str:
        return FakeConn.answers.get(command, f"output of {command}\n")

    def read_channel(self) -> str:
        return ""

    def disconnect(self) -> None:
        pass


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The live seam of section 13 (as tests/test_platforms.py): no BOGO_REPLAY, a fake ConnectHandler."""
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeConn)
    monkeypatch.setattr(FakeConn, "answers", {})
    login = json.dumps({"user": "ops", "password": "pw-in-test"})  # a made-up login of the test
    monkeypatch.setattr(keyring, "get_password", lambda service, profile: login)
    clock = {"t": 0.0}
    monkeypatch.setattr(device, "time", SimpleNamespace(monotonic=lambda: clock["t"],
                                                        sleep=lambda s: clock.update(t=clock["t"] + s)))

    def no_keyboard(*a: object) -> str:
        raise AssertionError("the keyboard was asked")

    monkeypatch.setattr("builtins.input", no_keyboard)
    monkeypatch.setattr("getpass.getpass", no_keyboard)
    return tmp_path


def r1_live_answers() -> dict[str, str]:
    folder = GOLDEN / "answers" / "R1"
    return {c: (folder / f"{slug(c)}.txt").read_text(encoding="utf-8")
            for c in ("show ip route", "show cdp neighbors detail", "show ip interface brief", "show running-config")}


# === 3.1: signatures ================================================================================

def test_3_1_new_signatures() -> None:
    # 90.48 3.1: snapshot(d, vrfs: list[str] = []); Snapshot(..., vrf_routes=None) last;
    # SnapshotDiff(..., vrfs_only_before=None, vrfs_only_after=None) last
    p = inspect.signature(snapshot).parameters
    assert list(p) == ["d", "vrfs"], list(p)
    assert p["vrfs"].default == []
    # changed 2026-12-14 (DESIGN.md 91.10 1f-4, 1f-12): Snapshot and SnapshotDiff gain two keyword-only parameters
    # each, after these; the parameters a call can give by position are compared
    sp = [x for x in inspect.signature(Snapshot).parameters.values() if x.kind != x.KEYWORD_ONLY]
    assert sp[-1].name == "vrf_routes" and sp[-1].default is None, [x.name for x in sp]
    dp = [x for x in inspect.signature(SnapshotDiff).parameters.values() if x.kind != x.KEYWORD_ONLY]
    assert [x.name for x in dp[-2:]] == ["vrfs_only_before", "vrfs_only_after"], [x.name for x in dp]
    assert dp[-1].default is None and dp[-2].default is None


def test_c_3_1_old_positional_calls_still_work() -> None:
    # 90.48 3.1: every call written today keeps working, positional calls of the tests included
    s = Snapshot("R1", "iosxe", T, [route_row("", "10.1.0.0", "16", "10.0.0.1")], [], [], Config(R1, "", ""))
    assert len(routes(s)) == 1
    assert not compare(s, Snapshot("R1", "iosxe", T, list(s.routes), [], [], Config(R1, "", "")))


def test_6_6_old_positional_calls_read_no_vrf() -> None:
    # 90.48 3.1, 6.6: a Snapshot made without vrf_routes read no vrf; a SnapshotDiff made the old way lists none
    s = Snapshot("R1", "iosxe", T, [], [], [], Config(R1, "", ""))
    needs_4b(s)
    assert s.vrf_routes == {} and s.vrfs == []
    d = compare(s, s)
    assert d.vrfs_only_before == [] and d.vrfs_only_after == []  # type: ignore[attr-defined]


def test_6_default_list_is_never_changed(replay: Path) -> None:
    # 90.48 3.1: "The default list is never changed by the function"
    snap_vrfs(R1, ["BLUE", "BLUE"])
    snapshot(R1)
    snap_vrfs(R1, [])
    assert inspect.signature(snapshot).parameters["vrfs"].default == []


# === 1 (4b half): snapshot(d, vrfs=[]) is snapshot(d), byte for byte ===============================

@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "junos", "asa"])
@pytest.mark.parametrize("empty", [[], ()], ids=["list", "tuple"])
def test_01_no_names_is_exactly_today(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                      platform: str, empty: Any) -> None:
    # 90.48 6.3, 9.1, 13 test 1: [] and () give today's commands, rows and file (version 1); no need("vrfs")
    # check with an empty list, so junos and asa work as today
    g, d = golden(platform), BY_PLATFORM[platform]
    s = snap_vrfs(d, empty)
    # changed 2026-12-14 (DESIGN.md 91.10 step 1f-a; the goldens are never made again, the changes are written here by
    # hand): on ios, iosxe and junos the neighbour rows gain the last column mgmt_addresses (1e-5); junos reads IPv6
    # whole from the answers it already reads (X168): two inet6.0 rows after the IPv4 ones, ipv6_address on every
    # interface row (1d-b), and the ~ line names the IPv6 addresses (1f-13); ios and iosxe have no IPv6 answer in these
    # folders (U8, X167). Their files are of version 3 (1f-8): as_030 takes out what 1f-a adds, and the rest is the
    # golden file byte for byte. nxos and asa: as before (G12).
    if platform in ("ios", "iosxe", "junos"):
        g["snapshot"]["neighbors"] = [c + ["mgmt_addresses"] for c in g["snapshot"]["neighbors"]]
    if platform == "junos":
        g["snapshot"]["routes"] += [g["snapshot"]["routes"][0]] * 2
        g["snapshot"]["interfaces"] = [c + ["ipv6_address"] for c in g["snapshot"]["interfaces"]]
        g["compare"]["str"] = "Interfaces\n  ~ ge-0/0/3:  up/down ipv6 none, now  up/up ipv6 none"
    old = as_030 if platform in ("ios", "iosxe", "junos") else str
    assert {"routes": [r.columns for r in s.routes], "neighbors": [r.columns for r in s.neighbors],
            "interfaces": [r.columns for r in s.interfaces], "config": s.config.text,
            "record": rows()} == g["snapshot"]
    assert s.vrfs == [] and s.vrf_routes == {}
    first = tmp_path / "first.json"
    s.save(str(first))
    assert blank_times(old(first.read_text(encoding="utf-8"))) == blank_times(golden_file(platform, 1))
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "answers-2"))
    second = tmp_path / "second.json"
    snap_vrfs(d, empty).save(str(second))
    assert blank_times(old(second.read_text(encoding="utf-8"))) == blank_times(golden_file(platform, 2))
    diff = compare(load_snapshot(str(first)), load_snapshot(str(second)))
    assert {"str": str(diff), "bool": bool(diff), "repr": repr(diff)} == g["compare"]
    assert diff.vrfs_only_before == [] and diff.vrfs_only_after == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "junos", "asa"])
def test_c_01_version_1_files_of_today_load_and_save_again(tmp_path: Path, platform: str) -> None:
    # 90.48 9.1, 9.3, 16: a version 1 file (the goldens, written by 1af6320) still loads, and saves as version 1
    s = load_snapshot(str(GOLDEN / f"{platform}-1.json"))
    out = tmp_path / "again.json"
    s.save(str(out))
    assert blank_times(out.read_text(encoding="utf-8")) == blank_times(golden_file(platform, 1))


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "junos", "asa"])
def test_17_version_1_file_reads_no_vrf(platform: str) -> None:
    # 90.48 6.6: s.vrfs is [] for every file of version 1
    s = load_snapshot(str(GOLDEN / f"{platform}-1.json"))
    needs_4b(s)
    assert s.vrfs == [] and s.vrf_routes == {}


def test_01_snapshot_with_no_argument_reads_no_vrf(replay: Path) -> None:
    # 90.48 6.6: [] for a snapshot taken with no names
    s = snapshot(R1)
    needs_4b(s)
    assert s.vrfs == [] and s.vrf_routes == {}


# === 18: the refusals before the session =============================================================

REFUSALS: list[tuple[Device, Any, type, str]] = [
    (R1, "BLUE", TypeError, "snapshot: vrfs takes a list of vrf names, such as vrfs=[\"BLUE\"], not str."),
    (R1, None, TypeError, "snapshot: vrfs takes a list of vrf names, such as vrfs=[\"BLUE\"], not NoneType."),
    (R1, {"BLUE"}, TypeError, "snapshot: vrfs takes a list of vrf names, such as vrfs=[\"BLUE\"], not set."),
    (R1, [1], TypeError, "snapshot: a vrf name is a text, not int."),
    (R1, ("BLUE", None), TypeError, "snapshot: a vrf name is a text, not NoneType."),
    # contract unclear: 6.1 puts "the kind of vrfs (3.3)" before the name rule, and 3.3 covers the items;
    # read so: an item of the wrong kind is refused before a bad name earlier in the list
    (R1, ["A B", 1], TypeError, "snapshot: a vrf name is a text, not int."),
    (R1, ["A B"], ValueError, NAME_RULE.format(name="A B")),
    (R1, [""], ValueError, NAME_RULE.format(name="")),
    (R1, ["BLUE", "A|B", "C D"], ValueError, NAME_RULE.format(name="A|B")),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 6.3, DECISION 59): "ios, iosxe, nxos, junos."
    (FW1, ["BLUE"], ValueError,
     "snapshot() with vrfs does not work on platform 'asa' (FW1). Supported platforms: ios, iosxe, nxos, junos."),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 6.3, DECISION 59): "ios, iosxe, nxos, junos."
    (W1, ["BLUE"], ValueError,
     "snapshot() with vrfs does not work on platform 'aireos' (W1). Supported platforms: ios, iosxe, nxos, junos."),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 7.1, DECISION 59): the two JUNOS_LATER rows
    # removed (cases 45 and 47 of tests/test_vrf_junos_independent.py take their place)
    (SW1, "BLUE", TypeError, "snapshot: vrfs takes a list of vrf names, such as vrfs=[\"BLUE\"], not str."),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 6.3, DECISION 59): "ios, iosxe, nxos, junos."
    (FW1, ["A B"], ValueError,  # 6.1: need("vrfs") comes before the name rule
     "snapshot() with vrfs does not work on platform 'asa' (FW1). Supported platforms: ios, iosxe, nxos, junos."),
    (N1, ["default"], ValueError, NXOS_DEFAULT),
    (N1, ["all"], ValueError, NXOS_ALL),
    (N1, ["BLUE", "all", "default"], ValueError, NXOS_ALL),
    (N1, ["BLUE", "default", "all"], ValueError, NXOS_DEFAULT),
    (N1, ["default", "A B"], ValueError, NAME_RULE.format(name="A B")),  # 6.1: the name rule first
]


@pytest.mark.parametrize("d, names, kind, message", REFUSALS,
                         ids=[f"{d.platform}-{i}" for i, (d, *_) in enumerate(REFUSALS)])
def test_18_refused_before_anything_is_sent(replay: Path, d: Device, names: Any, kind: type, message: str) -> None:
    # 90.48 3.3, 3.4, 3.8, 6.1, 6.2: the exact error, nothing sent, no record row; never a VrfError
    with pytest.raises(Exception) as e:
        snap_vrfs(d, names)
    assert type(e.value) is kind, f"{type(e.value).__name__}: {e.value}"
    assert str(e.value) == message
    assert device.record() == []


def test_18_netmiko_platform_keeps_todays_sentence_first(replay: Path) -> None:
    # 90.48 6.1: today's need("interfaces") comes first, before the kind of vrfs
    with pytest.raises(ValueError, match=r"platform 'netmiko:juniper_junos' \(J1\)\. Supported platforms: "):
        snap_vrfs(J1, "BLUE")
    assert device.record() == []


# === 19: the reads, in order; a name twice read once; s.vrfs ========================================

@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos"])
@pytest.mark.parametrize("given", [["A", "B", "A"], ("A", "B", "A")], ids=["list", "tuple"])
def test_19_reads_in_order_a_name_twice_read_once(replay: Path, platform: str, given: Any) -> None:
    # 90.48 6.2, 6.4, 6.6, 10.4: global routes, then each vrf in the order given (A once), then today's reads
    d = BY_PLATFORM[platform]
    table = nxos_table if platform == "nxos" else ios_table
    for name in ("A", "B"):
        put(replay, d.name, f"show ip route vrf {name}", table(name))
    s = snap_vrfs(d, given)
    today = [r[1] for r in golden(platform)["snapshot"]["record"]]
    assert commands() == [today[0], "show ip route vrf A", "show ip route vrf B", *today[1:]]
    assert rows()[1:3] == [[d.name, "show ip route vrf A", True, ""], [d.name, "show ip route vrf B", True, ""]]
    assert s.vrfs == ["A", "B"] and list(s.vrf_routes) == ["A", "B"]
    g = golden(platform)["snapshot"]
    if platform != "nxos":  # changed 2026-12-14 (DESIGN.md 91.10 1e-5): the neighbour rows gain mgmt_addresses, last
        g["neighbors"] = [c + ["mgmt_addresses"] for c in g["neighbors"]]
    assert [r.columns for r in s.routes] == g["routes"]  # 6.6: s.routes is the global table, as today
    assert ([r.columns for r in s.neighbors], [r.columns for r in s.interfaces], s.config.text) == (
        g["neighbors"], g["interfaces"], g["config"])
    count = 6 if platform == "nxos" else 3
    for name in ("A", "B"):
        assert len(s.vrf_routes[name]) == count
        assert all(r["vrf"] == name for r in s.vrf_routes[name])


def test_19_order_is_the_order_given(replay: Path) -> None:
    # 90.48 6.2: "read once, at its first place"
    for name in ("A", "B"):
        put(replay, "R1", f"show ip route vrf {name}", ios_table(name))
    s = snap_vrfs(R1, ["B", "A", "B", "A"])
    assert [c for c in commands() if " vrf " in c] == ["show ip route vrf B", "show ip route vrf A"]
    assert s.vrfs == ["B", "A"]


def test_19_vrfs_is_read_only_and_derived(replay: Path) -> None:
    # 90.48 3.1, 6.6 (DECISION 8): a read-only property, list(s.vrf_routes), never stored
    s = snap_vrfs(R1, ["BLUE"])
    with pytest.raises(AttributeError):
        s.vrfs = ["X"]
    s.vrfs.append("X")
    assert s.vrfs == ["BLUE"]
    s.vrf_routes["RED"] = []
    assert s.vrfs == ["BLUE", "RED"]


def test_19_vrf_column_is_written_by_bogolang(replay: Path) -> None:
    # 90.48 6.6: "Each row's vrf column holds the name of its VRF, written by Bogolang": the proof line with
    # spaces around (accepted by the proof of 4.4) is not the template's own line
    put(replay, "R1", "show ip route vrf BLUE", IOS_BLUE.replace("Routing Table: BLUE", "  Routing Table: BLUE  "))
    s = snap_vrfs(R1, ["BLUE"])
    assert len(s.vrf_routes["BLUE"]) == 3 and [r["vrf"] for r in s.vrf_routes["BLUE"]] == ["BLUE"] * 3


def test_19_empty_table_and_route_not_found(replay: Path) -> None:
    # 90.48 6.6: an empty table is an empty list; a row with an empty network is not kept (NX-OS Route not found)
    put(replay, "R1", "show ip route vrf EMPTY", IOS_EMPTY.format(name="EMPTY"))
    put(replay, "N1", "show ip route vrf EMPTY", NXOS_NOT_FOUND.format(name="EMPTY"))
    assert snap_vrfs(R1, ["EMPTY"]).vrf_routes == {"EMPTY": []}
    s = snap_vrfs(N1, ["EMPTY"])
    assert s.vrf_routes == {"EMPTY": []}
    assert repr(routes(s, vrf="EMPTY")) == "RouteTable(0 routes)"


@pytest.mark.parametrize("name", ["default", "all", "global"])
def test_19_ios_default_all_global_are_names_like_any_other(replay: Path, name: str) -> None:
    # 90.48 6.2: "On ios and iosxe both names are read like any other"
    put(replay, "R1", f"show ip route vrf {name}", ios_table(name))
    s = snap_vrfs(R1, [name])
    assert s.vrfs == [name] and len(s.vrf_routes[name]) == 3


def test_19_repr_and_equality(replay: Path) -> None:
    # 90.48 6.6: repr is today's text with ", N vrfs" before the closing bracket; == compares the vrf tables
    put(replay, "R1", "show ip route vrf EMPTY", IOS_EMPTY.format(name="EMPTY"))
    plain = snapshot(R1)
    s = snap_vrfs(R1, ["BLUE", "EMPTY"])
    assert repr(s) == repr(plain)[:-1] + REPR_VRFS.format(n=2) + ")"
    assert repr(plain).endswith(" config lines)")  # today's text when no vrf was read
    assert s != plain
    assert s == snap_vrfs(R1, ["BLUE", "EMPTY"])
    assert s != snap_vrfs(R1, ["BLUE"])


# === 20: all or nothing; part d of 4.5 ==============================================================

def test_20_no_proof_under_replay(replay: Path) -> None:
    # 90.48 4.5 a, c, d; 6.5: under BOGO_REPLAY part d is "snapshot() returned nothing." only
    put(replay, "R1", "show ip route vrf A", ios_table("A"))
    p = put(replay, "R1", "show ip route vrf B", "% IP routing table B does not exist\n")
    got: list[Any] = []
    e = vrf_error(lambda: got.append(snap_vrfs(R1, ["A", "B"])))
    assert got == []
    assert str(e) == (
        "R1 has no vrf 'B', or did not answer 'show ip route vrf B' with its table: the answer holds no line "
        "'Routing Table: B'. It said: '% IP routing table B does not exist'. vrfs(d) lists the vrfs of a device "
        f"that have an IPv4 or an IPv6 table; a vrf name is case-sensitive. Under --replay this answer is the saved "
        f"file {p}." + RETURNED)  # changed 2026-12-15 (DESIGN.md 91.16, M38)
    assert (e.device, e.vrf) == ("R1", "B")  # type: ignore[attr-defined]
    # 6.4: the global routes, then A, then B; nothing after B is needed to tell the error
    assert commands()[:3] == ["show ip route", "show ip route vrf A", "show ip route vrf B"]


def test_20_no_proof_on_nxos_under_replay(replay: Path) -> None:
    # 90.48 4.5 a, c, d on nxos (the golden answer of NOSUCH)
    e = vrf_error(lambda: snap_vrfs(N1, ["NOSUCH"]))
    assert str(e) == (
        "N1 has no vrf 'NOSUCH', or did not answer 'show ip route vrf NOSUCH' with its table: the answer holds no "
        "line 'IP Route Table for VRF \"NOSUCH\"'. It said: '% VRF NOSUCH not found'. vrfs(d) lists the vrfs of a "
        "device that have an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the saved file "
        + saved_path(replay, "N1", "show ip route vrf NOSUCH") + "." + RETURNED)


def test_20_part_b_then_c_then_d(replay: Path) -> None:
    # 90.48 4.5: parts in the order a, b, c, d
    p = put(replay, "R2", "show ip route vrf default", "% IP routing table default does not exist\n")
    e = vrf_error(lambda: snap_vrfs(R2, ["default"]))
    assert str(e) == (
        "R2 has no vrf 'default', or did not answer 'show ip route vrf default' with its table: the answer holds "
        "no line 'Routing Table: default'. It said: '% IP routing table default does not exist'. vrfs(d) lists the "
        "vrfs of a device that have an IPv4 or an IPv6 table; a vrf name is case-sensitive. The global table is read "
        f"with routes(d), with no vrf. Under --replay this answer is the saved file {p}." + RETURNED)  # changed 2026-12-15 (DESIGN.md 91.16, M38)


def test_20_proof_of_another_vrf_under_replay(replay: Path) -> None:
    # 90.48 4.5 a', c, d: after a' only "snapshot() returned nothing."
    p = put(replay, "R1", "show ip route vrf B", ios_table("RED"))
    e = vrf_error(lambda: snap_vrfs(R1, ["B"]))
    assert str(e) == (
        "R1 did not answer 'show ip route vrf B' with the table of the vrf 'B': the answer is the table of 'RED'. "
        f"A vrf name is case-sensitive. Under --replay this answer is the saved file {p}." + SHARED + RETURNED)
    assert (e.device, e.vrf) == ("R1", "B")  # type: ignore[attr-defined]


def test_20_no_proof_live_gives_both_sentences_of_part_d(live: Path) -> None:
    # 90.48 4.5 d (DECISION 18, 25): without BOGO_REPLAY, after part a, both sentences
    FakeConn.answers = {**r1_live_answers(), "show ip route vrf A": ios_table("A")}  # B: "output of ..."
    got: list[Any] = []
    e = vrf_error(lambda: got.append(snap_vrfs(R1, ["A", "B"])))
    assert got == []
    assert str(e) == (
        "R1 has no vrf 'B', or did not answer 'show ip route vrf B' with its table: the answer holds no line "
        "'Routing Table: B'. It said: 'output of show ip route vrf B'. vrfs(d) lists the vrfs of a device that "
        "have an IPv4 or an IPv6 table; a vrf name is case-sensitive." + RETURNED + TAKE_BOTH)  # changed 2026-12-15 (DESIGN.md 91.16, M38)
    assert commands()[:3] == ["show ip route", "show ip route vrf A", "show ip route vrf B"]


def test_20_proof_of_another_vrf_live(live: Path) -> None:
    # 90.48 4.5 d: "only after part a (not after a')": live a' ends with "snapshot() returned nothing."
    FakeConn.answers = {**r1_live_answers(), "show ip route vrf B": ios_table("RED")}
    e = vrf_error(lambda: snap_vrfs(R1, ["B"]))
    assert str(e) == (
        "R1 did not answer 'show ip route vrf B' with the table of the vrf 'B': the answer is the table of 'RED'. "
        "A vrf name is case-sensitive." + RETURNED)


def test_20_live_snapshot_with_proof_succeeds(live: Path) -> None:
    # 90.48 6.4: one session, the reads in order, over the live seam
    FakeConn.answers = {**r1_live_answers(), "show ip route vrf A": ios_table("A")}
    s = snap_vrfs(R1, ["A"])
    assert s.vrfs == ["A"] and len(s.vrf_routes["A"]) == 3
    # changed 2026-12-14 (DESIGN.md 91.10 1f-5): the IPv6 table is asked after the commands of 0.3.0; the fake session
    # answers it with no table, so the IPv6 part is not read and nothing more is sent
    assert commands() == ["show ip route", "show ip route vrf A", "show cdp neighbors detail",
                          "show ip interface brief", "show running-config", "show ipv6 route"]


# === 21: routes(s, vrf=...) by the branches of section 7 ============================================

@pytest.mark.parametrize("value", [None, "", False, 0], ids=["None", "empty", "False", "0"])
def test_21_false_value_is_the_global_table(replay: Path, value: Any) -> None:
    # 90.48 7.2: a false vrf gives s.routes, the global table only, equal to the golden
    s = snap_vrfs(R1, ["BLUE"])
    assert outcome(lambda: routes(s, vrf=value)) == golden("iosxe")["snapshot_calls"]["routes(s)"]
    assert outcome(lambda: routes(s)) == golden("iosxe")["snapshot_calls"]["routes(s)"]


@pytest.mark.parametrize("value", [None, ""], ids=["None", "empty"])
def test_c_21_false_value_on_todays_snapshot(replay: Path, value: Any) -> None:
    # 90.48 7.2, 13 test 21: None and "" equal the golden on a snapshot taken with no names
    s = snapshot(R1)
    assert outcome(lambda: routes(s, vrf=value)) == golden("iosxe")["snapshot_calls"]["routes(s)"]


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos"])
def test_21_a_name_read_gives_its_table(replay: Path, platform: str) -> None:
    # 90.48 7.3: the table read, the same routes as routes(d, vrf="BLUE") gave on the device (the golden)
    d = BY_PLATFORM[platform]
    s = snap_vrfs(d, ["BLUE"])
    start = len(device.record())
    assert route_list(routes(s, vrf="BLUE")) == golden(platform)["calls"]["routes(d, vrf='BLUE')"]["result"]
    assert len(device.record()) == start  # no device contacted


def test_21_vrf_table_wins_over_rows_of_s_routes() -> None:
    # 90.48 7.3 before 7.4: a key of s.vrf_routes gives that table, even when s.routes carries the name too
    s = hand([route_row("BLUE", "10.31.0.0", "16", "10.30.1.2")], {"BLUE": []})
    assert repr(routes(s, vrf="BLUE")) == "RouteTable(0 routes)"


def test_21_nxos_default_by_todays_rule(replay: Path) -> None:
    # 90.48 7.4 (DECISION 7): routes(nxos_snapshot, vrf="default") keeps giving the global table
    s = snap_vrfs(N1, ["BLUE"])
    assert outcome(lambda: routes(s, vrf="default")) == golden("nxos")["snapshot_calls"]["routes(s, vrf='default')"]


def test_21_hand_made_rows_of_a_vrf_in_s_routes() -> None:
    # 90.48 7.4: today's rule kept: the rows of s.routes whose vrf column equals the value
    s = hand([route_row("RED", "10.40.0.0", "16", "10.30.1.2"), route_row("", "10.1.0.0", "16", "10.0.0.1")],
             {"BLUE": []})
    assert [str(r.net) for r in routes(s, vrf="RED")] == ["10.40.0.0/16"]


def test_21_sentence_when_the_snapshot_read_vrfs() -> None:
    # 90.48 7.5 first branch
    s = hand([route_row("", "10.1.0.0", "16", "10.0.0.1")],
             {"BLUE": [route_row("BLUE", "10.31.0.0", "16", "10.30.1.2")], "GREEN": []})
    e = vrf_error(lambda: routes(s, vrf="RED"))
    assert str(e) == ("The snapshot of R1 holds no route of the vrf 'RED'. It read the vrfs: BLUE, GREEN. "
                      "snapshot(d, vrfs=[..., \"RED\"]) reads it too.")
    assert (e.device, e.vrf) == ("R1", "RED")  # type: ignore[attr-defined]


def test_21_sentence_on_an_nxos_snapshot(replay: Path) -> None:
    # 90.48 7.5 second branch (DECISION 26): today's first sentences kept, one sentence more
    s = snapshot(N1)
    e = vrf_error(lambda: routes(s, vrf="BLUE"))
    today = golden("nxos")["snapshot_calls"]["routes(s, vrf='BLUE')"]["raises"][1]
    assert today == "The snapshot of N1 holds no route of the vrf 'BLUE'. It holds: default."
    assert str(e) == today + " snapshot(d, vrfs=[\"BLUE\"]) reads one."
    assert (e.device, e.vrf) == ("N1", "BLUE")  # type: ignore[attr-defined]


def test_21_sentence_on_a_snapshot_with_no_vrf(replay: Path) -> None:
    # 90.48 7.5 third branch; the first sentence of today kept word for word (16 point 5)
    s = snapshot(R1)
    e = vrf_error(lambda: routes(s, vrf="BLUE"))
    assert str(e) == ("The snapshot of R1 holds no route of the vrf 'BLUE'. It holds the main table only: it was "
                      "taken with no vrf. snapshot(d, vrfs=[\"BLUE\"]) reads one.")
    assert (e.device, e.vrf) == ("R1", "BLUE")  # type: ignore[attr-defined]


def test_21_sentence_on_a_version_1_file() -> None:
    # 90.48 7.5 third branch, on a file of today
    s = load_snapshot(str(GOLDEN / "iosxe-1.json"))
    e = vrf_error(lambda: routes(s, vrf="GREEN"))
    assert str(e) == ("The snapshot of R1 holds no route of the vrf 'GREEN'. It holds the main table only: it was "
                      "taken with no vrf. snapshot(d, vrfs=[\"GREEN\"]) reads one.")


def test_21_vrf_1_is_a_vrf_error() -> None:
    # 90.48 3.2, 7.1, 7.5: a true value that is not a text: VrfError, .vrf the value as given, written f"{vrf}"
    s = hand([route_row("", "10.1.0.0", "16", "10.0.0.1")])
    e = vrf_error(lambda: routes(s, vrf=1))  # type: ignore[arg-type]
    assert str(e) == ("The snapshot of R1 holds no route of the vrf '1'. It holds the main table only: it was "
                      "taken with no vrf. snapshot(d, vrfs=[\"1\"]) reads one.")
    assert e.vrf == 1  # type: ignore[attr-defined]


def test_21_a_list_is_never_looked_up_in_the_dict() -> None:
    # 90.48 7.3: "a list never raises a new TypeError there"
    s = hand([], {"BLUE": []})
    e = vrf_error(lambda: routes(s, vrf=["BLUE"]))  # type: ignore[arg-type]
    assert str(e).startswith("The snapshot of R1 holds no route of the vrf '['BLUE']'. It read the vrfs: BLUE.")


# === 22: compare ======================================================================================

def test_22_vrf_unchanged_on_both_sides_is_todays_text(replay: Path, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    # 90.48 8.2, 8.3: the vrf read by both, unchanged: the text of the golden, byte for byte
    before = snap_vrfs(R1, ["BLUE"])
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "answers-2"))
    after = snap_vrfs(R1, ["BLUE"])
    d = compare(before, after)
    assert str(d) == golden("iosxe")["compare"]["str"] and bool(d)
    assert d.vrfs_only_before == [] and d.vrfs_only_after == []  # type: ignore[attr-defined]


def test_22_a_route_changed_inside_a_vrf(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 90.48 8.3: vrf rows after the rows of the global table, each printed with " (vrf NAME)"
    before = snap_vrfs(R1, ["BLUE"])
    put(tmp_path / "answers-2", "R1", "show ip route vrf BLUE",
        IOS_BLUE.replace("S        10.31.0.0/16 [1/0] via 10.30.1.2", "S        10.33.0.0/16 [1/0] via 10.30.1.2"))
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "answers-2"))
    after = snap_vrfs(R1, ["BLUE"])
    d = compare(before, after)
    assert [r["network"] for r in d.routes_added] == ["10.99.0.0", "10.33.0.0"]
    assert [r["network"] for r in d.routes_removed] == ["10.50.0.0", "10.31.0.0"]
    assert str(d) == golden("iosxe")["compare"]["str"].replace(
        "Routes\n  + S 10.99.0.0/16 via 10.20.30.3\n  - B 10.50.0.0/16 via 192.0.2.1\n",
        "Routes\n  + S 10.99.0.0/16 via 10.20.30.3\n  + S 10.33.0.0/16 via 10.30.1.2 (vrf BLUE)\n"
        "  - B 10.50.0.0/16 via 192.0.2.1\n  - S 10.31.0.0/16 via 10.30.1.2 (vrf BLUE)\n")


def test_22_vrfs_compared_in_the_order_of_a() -> None:
    # 90.48 8.3: "Each VRF read by both, in the order of a.vrfs"
    a = hand([], {"B": [route_row("B", "10.2.0.0", "16", "10.0.0.2")], "A": [route_row("A", "10.1.0.0", "16", "10.0.0.1")]})
    b = hand([], {"A": [], "B": []})
    d = compare(a, b)
    assert [r["network"] for r in d.routes_removed] == ["10.2.0.0", "10.1.0.0"]
    assert d.routes_added == [] and bool(d)
    assert str(d) == "Routes\n  - S 10.2.0.0/16 via 10.0.0.2 (vrf B)\n  - S 10.1.0.0/16 via 10.0.0.1 (vrf A)"


def test_22_global_and_vrf_tables_never_mix() -> None:
    # 90.48 8.2, 8.3: the global table against the global table, each vrf against itself
    a = hand([route_row("", "10.31.0.0", "16", "10.30.1.2")], {"BLUE": []})
    b = hand([], {"BLUE": [route_row("BLUE", "10.31.0.0", "16", "10.30.1.2")]})
    d = compare(a, b)
    assert str(d) == ("Routes\n  + S 10.31.0.0/16 via 10.30.1.2 (vrf BLUE)\n"
                      "  - S 10.31.0.0/16 via 10.30.1.2")


ONE_SIDE: list[tuple[dict[str, list[Row]] | None, dict[str, list[Row]] | None, list[str], list[str], str]] = [
    ({"BLUE": [route_row("BLUE", "10.31.0.0", "16", "10.30.1.2")]}, None, ["BLUE"], [],
     "VRFs\n  BLUE: read before only, its routes are not compared"),
    (None, {"RED": [route_row("RED", "10.32.0.0", "16", "10.30.1.2")]}, [], ["RED"],
     "VRFs\n  RED: read after only, its routes are not compared"),
    ({"Z": [], "GREEN": [], "A": []}, {"GREEN": [], "RED": [], "B": []}, ["Z", "A"], ["RED", "B"],
     "VRFs\n  Z: read before only, its routes are not compared\n  A: read before only, its routes are not compared\n"
     "  RED: read after only, its routes are not compared\n  B: read after only, its routes are not compared"),
]


@pytest.mark.parametrize("va, vb, only_before, only_after, text", ONE_SIDE, ids=["before", "after", "both"])
def test_22_vrf_read_by_one_snapshot_only(va: Any, vb: Any, only_before: list[str], only_after: list[str],
                                          text: str) -> None:
    # 90.48 8.4, 8.5, 8.6 (DECISION 6, 29): names in the order of their snapshot; before-only lines first;
    # routes of such a vrf are not compared; bool(diff) is true
    a, b = hand([], va if va is not None else {}), hand([], vb if vb is not None else {})
    d = compare(a, b)
    assert d.vrfs_only_before == only_before and d.vrfs_only_after == only_after  # type: ignore[attr-defined]
    assert d.routes_added == [] and d.routes_removed == []
    assert bool(d) is True
    assert str(d) == text


def test_22_vrfs_section_comes_after_routes() -> None:
    # 90.48 8.5: "after Routes"
    a = hand([route_row("", "10.1.0.0", "16", "10.0.0.1")], {"BLUE": []})
    b = hand([], {})
    assert str(compare(a, b)) == ("Routes\n  - S 10.1.0.0/16 via 10.0.0.1\n"
                                  "VRFs\n  BLUE: read before only, its routes are not compared")


def test_22_vrfs_section_comes_before_neighbours(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 90.48 8.5, 8.7: the section sits between Routes and the unchanged sections after it
    before = snap_vrfs(R1, ["BLUE"])
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "answers-2"))
    after = snapshot(R1)
    text = golden("iosxe")["compare"]["str"]
    assert str(compare(before, after)) == text.replace(
        "\nNeighbours\n", "\nVRFs\n  BLUE: read before only, its routes are not compared\nNeighbours\n")


def test_22_vrf_on_both_sides_no_change() -> None:
    # 90.48 8.5, 8.6: no difference anywhere: today's text and false
    rows_ = [route_row("BLUE", "10.31.0.0", "16", "10.30.1.2")]
    d = compare(hand([], {"BLUE": rows_}), hand([], {"BLUE": list(rows_)}))
    assert str(d) == "No difference." and not d
    assert d.vrfs_only_before == [] and d.vrfs_only_after == []  # type: ignore[attr-defined]


def test_c_22_no_vrf_on_either_side() -> None:
    # 90.48 8.5: with no vrf read on either side the text is today's
    d = compare(hand([route_row("", "10.1.0.0", "16", "10.0.0.1")]), hand([]))
    assert str(d) == "Routes\n  - S 10.1.0.0/16 via 10.0.0.1" and bool(d)


# === 17: the file, version 1 and version 2 ==========================================================

def _expected_v2(platform: str, saved: dict[str, Any]) -> None:
    """9.2: version 1 with one key more, "vrfs", right after "routes"; everything else as in version 1."""
    v1 = json.loads(blank_times(golden_file(platform, 1)))
    keys = list(v1)
    keys.insert(keys.index("routes") + 1, "vrfs")
    assert list(saved) == keys
    assert saved["version"] == 2
    for k in v1:
        if k not in ("version", "taken", "config_taken"):
            assert saved[k] == v1[k], k


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos"])
def test_17_vrfs_give_version_2_and_load_back_equal(replay: Path, tmp_path: Path, platform: str) -> None:
    # 90.48 9.1, 9.2, 9.3, 6.6: version 2 when a vrf was read; save then load gives the same snapshot
    d = BY_PLATFORM[platform]
    put(replay, d.name, "show ip route vrf EMPTY",
        NXOS_NOT_FOUND.format(name="EMPTY") if platform == "nxos" else IOS_EMPTY.format(name="EMPTY"))
    s = snap_vrfs(d, ["BLUE", "EMPTY"])
    f = tmp_path / "v2.json"
    s.save(str(f))
    # changed 2026-12-14 (DESIGN.md 91.10 1f-8, 1e-5): on ios and iosxe the file is of version 3 (families [4]: no IPv6
    # answer in this folder) and its neighbour rows hold mgmt_addresses; as_030 takes them out, the rest is version 2
    text = f.read_text(encoding="utf-8")
    saved = json.loads(blank_times(text if platform == "nxos" else as_030(text)))
    _expected_v2(platform, saved)
    assert list(saved["vrfs"]) == ["BLUE", "EMPTY"] and saved["vrfs"]["EMPTY"] == []
    assert saved["vrfs"]["BLUE"] == [{c: r[c] for c in r.columns} for r in s.vrf_routes["BLUE"]]
    assert all(isinstance(v, str) and row["vrf"] == "BLUE" for row in saved["vrfs"]["BLUE"] for v in row.values())
    back = load_snapshot(str(f))
    assert back == s and back.vrfs == ["BLUE", "EMPTY"]
    assert {k: [r.columns for r in v] for k, v in back.vrf_routes.items()} == {
        k: [r.columns for r in v] for k, v in s.vrf_routes.items()}
    assert route_list(routes(back, vrf="BLUE")) == golden(platform)["calls"]["routes(d, vrf='BLUE')"]["result"]
    assert not compare(s, back) and str(compare(s, back)) == "No difference."
    again = tmp_path / "again.json"
    back.save(str(again))
    assert again.read_text(encoding="utf-8") == f.read_text(encoding="utf-8")


def test_17_hand_made_snapshot_versions(tmp_path: Path) -> None:
    # 90.48 9.1: none read: version 1; at least one read (even an empty table): version 2
    plain, one = tmp_path / "plain.json", tmp_path / "one.json"
    hand([route_row("", "10.1.0.0", "16", "10.0.0.1")], {}).save(str(plain))
    hand([route_row("", "10.1.0.0", "16", "10.0.0.1")], {"BLÜE": []}).save(str(one))
    p, o = json.loads(plain.read_text(encoding="utf-8")), json.loads(one.read_text(encoding="utf-8"))
    assert p["version"] == 1 and "vrfs" not in p
    assert o["version"] == 2 and o["vrfs"] == {"BLÜE": []}
    back = load_snapshot(str(one))
    assert back.vrfs == ["BLÜE"] and repr(routes(back, vrf="BLÜE")) == "RouteTable(0 routes)"


def test_17_version_2_keeps_the_order_of_the_file(tmp_path: Path) -> None:
    # 90.48 9.2, 6.6: names in the order read; the loader keeps the order of the file
    f = tmp_path / "v2.json"
    j = json.loads(golden_file("iosxe", 1))
    j["version"] = 2
    j = {**{k: j[k] for k in list(j)[:list(j).index("routes") + 1]}, "vrfs": {"Z": [], "A": []},
         **{k: j[k] for k in list(j)[list(j).index("routes") + 1:]}}
    f.write_text(json.dumps(j, indent=1), encoding="utf-8")
    assert load_snapshot(str(f)).vrfs == ["Z", "A"]


# === 23: the loader sentences =========================================================================

def _file(tmp_path: Path, version: Any, vrfs: Any = "absent") -> Path:
    j = json.loads(golden_file("iosxe", 1))
    j["version"] = version
    if vrfs != "absent":
        j["vrfs"] = vrfs
    f = tmp_path / "f.json"
    f.write_text(json.dumps(j, indent=1), encoding="utf-8")
    return f


LOADER: list[tuple[Any, Any, str]] = [
    # changed 2026-12-14 (DESIGN.md 91.10 1f-9, M37a, M37c): version 3 is read now; one with no families is M37c
    (3, "absent", "{p} is a damaged snapshot file: 'families' is neither [4, 6] nor [4]."),
    (7, "absent", "{p} is a snapshot of version 7; this Bogolang reads versions 1, 2 and 3."),
    ("2", {"A": []}, "{p} is a snapshot of version '2'; this Bogolang reads versions 1, 2 and 3."),
    (1, {}, "{p} is a damaged snapshot file: a file of version 1 holds no 'vrfs'."),
    (1, {"A": []}, "{p} is a damaged snapshot file: a file of version 1 holds no 'vrfs'."),
    (2, "absent", DAMAGED_VRFS),
    (2, {}, DAMAGED_VRFS),
    (2, [], DAMAGED_VRFS),
    (2, "BLUE", DAMAGED_VRFS),
    (2, {"A": "x"}, DAMAGED_VRFS),
    (2, {"A": [1]}, DAMAGED_VRFS),
    (2, {"A": [{"vrf": "A"}, "row"]}, DAMAGED_VRFS),
    (2, {"A": {}}, DAMAGED_VRFS),
    (2, {"A B": []}, "{p} is a damaged snapshot file: 'A B' is not a vrf name."),
    (2, {"OK": [], "": []}, "{p} is a damaged snapshot file: '' is not a vrf name."),
    (2, {"A|B": []}, "{p} is a damaged snapshot file: 'A|B' is not a vrf name."),
]


@pytest.mark.parametrize("version, vrfs, message", LOADER, ids=[str(i) for i in range(len(LOADER))])
def test_23_loader_sentences(tmp_path: Path, version: Any, vrfs: Any, message: str) -> None:
    # 90.48 9.3: each a ValueError (never a VrfError), the exact sentence
    f = _file(tmp_path, version, vrfs)
    with pytest.raises(ValueError) as e:
        load_snapshot(str(f))
    assert type(e.value) is ValueError, type(e.value).__name__
    assert str(e.value) == message.format(p=str(f))


def test_c_23_loader_sentences_of_today_kept(tmp_path: Path) -> None:
    # 90.48 9.3: "The rest as today (not JSON, no format mark, damaged keys)"
    f = tmp_path / "bad.json"
    f.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        load_snapshot(str(f))
    f.write_text('{"format": "something else"}', encoding="utf-8")
    with pytest.raises(ValueError, match="not a snapshot file"):
        load_snapshot(str(f))


def test_23_version_2_with_a_good_empty_table_loads(tmp_path: Path) -> None:
    # 90.48 9.3, 6.6: an empty table is an empty list, not damage
    s = load_snapshot(str(_file(tmp_path, 2, {"A": []})))
    assert s.vrfs == ["A"] and s.vrf_routes == {"A": []}


# === 24: save checks the names ========================================================================

@pytest.mark.parametrize("vrf_routes, name", [({"A B": []}, "A B"), ({"": []}, ""), ({"OK": [], "A?B": []}, "A?B")],
                         ids=["space", "empty", "second"])
def test_24_save_refuses_a_bad_name_and_writes_nothing(tmp_path: Path, vrf_routes: dict[str, list[Row]],
                                                       name: str) -> None:
    # 90.48 9.4 (DECISION 17): the constructor stays free; save refuses before anything is written
    s = hand([route_row("", "10.1.0.0", "16", "10.0.0.1")], vrf_routes)
    new, old = tmp_path / "new.json", tmp_path / "old.json"
    old.write_text("old content", encoding="utf-8")
    for f in (new, old):
        with pytest.raises(ValueError) as e:
            s.save(str(f))
        assert type(e.value) is ValueError
        assert str(e.value) == (f"save: '{name}' is not a vrf name: use letters, digits, '_', '-', '.' or ':'. "
                                "Nothing was written.")
    assert not new.exists()
    assert old.read_text(encoding="utf-8") == "old content"
