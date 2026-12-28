"""Independent tests of step 4a of part 4 of 0.3.0 (VRF), DESIGN.md 90.48.

Written from the contract only (contract-draft.md, to become DESIGN.md 90.48), by a worker who never
read the implementation. The builder of step 4a may not edit this file: a disagreement goes to the
orchestrator with both readings.

Two kinds of test:
- COMPATIBILITY: what must stay exactly as Bogolang did at commit 1af6320. They compare against the
  goldens in tests/vrf_golden (captured there by tests/vrf_golden/capture.py, never run again). They
  pass today and must pass after the build.
- NEW BEHAVIOUR of 4a: `VrfError`, the proof of the table (4.4, 4.5), NX-OS `vrf="all"` refused,
  the warning at --save-replay (4.8), `vrfs(d)` (5), the conformance case f122 (4.9). They fail
  today, for the reason given in each failure message.

Every test is named after its case number in the table of section 13. Nothing is contacted: saved
answers under BOGO_REPLAY, or a fake netmiko.ConnectHandler (the seam of tests/test_platforms.py).
The sentences expected are written out in full; only the path of a saved answer, which depends on the
temporary folder, is filled in at run time (the token {P}).
"""
from __future__ import annotations

import importlib
import inspect
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import keyring
import netmiko
import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import routes
from bogolang.snapshot import compare, load_snapshot, snapshot

# --- what the contract leaves to the builder: one line each to change on a disagreement ------------
PRELUDE = "bogolang.prelude"          # 3.1: vrfs and VrfError are built-in names of the prelude
VRFS_HOME = "bogolang.routes"         # 3.1: vrfs lives in routes.py, in its __all__
VRFERROR_HOME = "bogolang.snapshot"   # 3.1: VrfError lives in snapshot.py, in its __all__
CONFORMANCE_CASE = "conformance/09_builtins/f122_routes_vrf_not_proved.bogo"       # 4.9
CONFORMANCE_SAVED = "conformance/_with/vrf_not_proved/saved/lab-r1/show_ip_route_vrf_nosuch.txt"  # 4.9
# ------------------------------------------------------------------------------------------------

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
GOLDEN = TESTS / "vrf_golden"

R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("10.20.30.102"), platform="ios")
N1 = Device(name="N1", ip=IP("10.20.30.5"), platform="nxos")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
SW2 = Device(name="sw2", ip=IP("192.0.2.15"), platform="junos")
SW3 = Device(name="sw3", ip=IP("192.0.2.16"), platform="junos")
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")
W1 = Device(name="W1", ip=IP("10.20.30.6"), platform="aireos")
J1 = Device(name="J1", ip=IP("10.20.30.7"), platform="netmiko:juniper_junos")
BY_PLATFORM = {"ios": R2, "iosxe": R1, "nxos": N1, "junos": SW1, "asa": FW1}

ALL_REFUSED = (  # 4.4, written out in full
    "routes: on nxos (N1) the vrf 'all' asks for the routes of every vrf in one answer. A route table of "
    "Bogolang belongs to one vrf, and a lookup in a mixed table could answer with a route of another vrf. "
    "Read one vrf at a time, for example: for name in vrfs(d): t = routes(d, vrf=name). The global table "
    "is read with routes(d), with no vrf.")
SHARED = (" Two vrf names share one saved file when they differ only by case or by signs other than a to z "
          "and 0 to 9.")

IOS_BLUE = (GOLDEN / "answers" / "R1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
NXOS_GLOBAL = (GOLDEN / "answers" / "N1" / "show_ip_route.txt").read_text(encoding="utf-8")
NXOS_BLUE = (GOLDEN / "answers" / "N1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
IOS_GLOBAL = (GOLDEN / "answers" / "R2" / "show_ip_route.txt").read_text(encoding="utf-8")


# --- helpers ------------------------------------------------------------------------------------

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


def built(name: str) -> Any:
    """A new built-in name of 4a, from the prelude; a clear failure while it does not exist."""
    value = getattr(importlib.import_module(PRELUDE), name, None)
    if value is None:
        pytest.fail(f"{name} is not a built-in name of the prelude (DESIGN.md 90.48 3.1): step 4a is not built")
    return value


def vrf_error(fn: Callable[[], Any]) -> BaseException:
    """Run fn, which must raise VrfError (a ValueError); say what it did instead."""
    try:
        got = fn()
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ != "VrfError":
            pytest.fail(f"expected VrfError, got {type(e).__name__}: {e}")
        assert isinstance(e, built("VrfError")) and isinstance(e, ValueError)
        return e
    pytest.fail(f"expected VrfError, the call returned {got!r}")


def rows(start: int = 0) -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()[start:]]


def commands() -> list[str]:
    return [e.command for e in device.record()]


def route_list(t: Any) -> list[list[Any]]:
    return [[str(r.net), r.protocol, str(r.next_hop), r.interface, r.distance, r.metric] for r in t]


def outcome(fn: Callable[[], Any], shape: Callable[[Any], Any] = route_list) -> dict[str, Any]:
    """The same shape as the goldens: result or raises, then the record rows the call added."""
    start = len(device.record())
    try:
        out: dict[str, Any] = {"result": shape(fn())}
    except Exception as e:  # noqa: BLE001
        out = {"raises": [type(e).__name__, str(e)]}
    out["record"] = rows(start)
    return out


# Changed on 2026-12-14 by DESIGN.md 91.10 1c-1: routes(d) on junos holds the rows of inet6.0 of the same answer
# after the IPv4 ones. The golden is never made again: the change is written here by hand (91.10 3.5).
JUNOS_INET6 = [["fe80::be24:11ff:fef8:f970/128", "Local", "None", "fxp0.0", 0, 0], ["ff02::2/128", "INET6", "None", "", 0, 0]]


def golden(platform: str) -> dict[str, Any]:
    g: dict[str, Any] = json.loads((GOLDEN / f"{platform}.json").read_text(encoding="utf-8"))
    if platform == "junos":  # the global table: routes(d), and a vrf that is a false value (DECISION 27)
        for key in ("routes(d)", "routes(d, vrf=None)", "routes(d, vrf='')", "routes(d, vrf=False)", "routes(d, vrf=0)"):
            g["calls"][key]["result"] = g["calls"][key]["result"] + JUNOS_INET6
    return g


_TIME = re.compile(r'^( "(?:taken|config_taken)": )".*"(,?)$', re.M)


def blank_times(text: str) -> str:
    """Section 13: the value of each line ` "taken": ...` or ` "config_taken": ...` is made ""."""
    return _TIME.sub(r'\1""\2', text)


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


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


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


# --- the live seam of 4.8 (as the fixture `live` of tests/test_platforms.py) ---------------------

class FakeConn:
    """A netmiko connection that answers from a table. Nothing leaves the machine."""
    answers: dict[str, str] = {}
    made: list[dict[str, Any]] = []

    def __init__(self, **kw: Any) -> None:
        FakeConn.made.append(kw)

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
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-11-16T03:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeConn)
    monkeypatch.setattr(FakeConn, "made", [])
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


# === 3.1: the new names ==========================================================================

def test_3_1_new_names_and_signatures() -> None:
    # 90.48 3.1: vrfs in routes.py, VrfError(ValueError) in snapshot.py, both in __all__ and the prelude
    vrfs, VrfError = built("vrfs"), built("VrfError")
    routes_mod, snap_mod = importlib.import_module(VRFS_HOME), importlib.import_module(VRFERROR_HOME)
    assert routes_mod.vrfs is vrfs and "vrfs" in routes_mod.__all__
    assert snap_mod.VrfError is VrfError and "VrfError" in snap_mod.__all__
    assert issubclass(VrfError, ValueError)
    # changed 2026-12-15 (DESIGN.md 91.16 1f-1): the docstring names both families
    assert (vrfs.__doc__ or "").strip().splitlines()[0] == ("The names of the VRFs of a device that have an IPv4 or an "
                                                             "IPv6 table.")
    assert list(inspect.signature(vrfs).parameters) == ["d"]


def test_3_1_routes_signature_unchanged() -> None:
    # 90.48 3.1: routes(source, vrf: str = "") unchanged (compatibility)
    p = inspect.signature(routes).parameters
    assert list(p) == ["source", "vrf"] and p["vrf"].default == ""


# === 1: routes(d) and snapshot(d) as the goldens (4a half) =======================================

@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "junos", "asa"])
def test_01_routes_and_snapshot_as_the_goldens(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               platform: str) -> None:
    # 90.48 13 test 1, 4.3, 6.3: the global table and snapshot(d) do exactly what 1af6320 did
    g, d = golden(platform), BY_PLATFORM[platform]
    assert outcome(lambda: routes(d)) == g["calls"]["routes(d)"]
    start = len(device.record())
    s = snapshot(d)
    # changed 2026-12-14 (DESIGN.md 91.10 step 1f-a; the goldens are never made again, the changes are written here by
    # hand): on ios, iosxe and junos the neighbour rows gain the last column mgmt_addresses (1e-5); junos reads IPv6
    # whole from the answers it already reads (X168): the two inet6.0 rows after the IPv4 ones, ipv6_address on every
    # interface row (1d-b), and the ~ line names the IPv6 addresses (1f-13); ios and iosxe have no IPv6 answer in these
    # folders (U8, X167), so their IPv4 rows are all they keep (1f-6). Every file is of version 3 (1f-8): as_030 takes
    # out what 1f-a adds, and the rest is the golden file byte for byte. nxos and asa: as before (G12).
    want = g["snapshot"]
    if platform in ("ios", "iosxe", "junos"):
        want["neighbors"] = [c + ["mgmt_addresses"] for c in want["neighbors"]]
    if platform == "junos":
        want["routes"] = want["routes"] + [want["routes"][0]] * 2
        want["interfaces"] = [c + ["ipv6_address"] for c in want["interfaces"]]
        g["compare"]["str"] = "Interfaces\n  ~ ge-0/0/3:  up/down ipv6 none, now  up/up ipv6 none"
        for call in ("routes(s)", "routes(s, vrf=None)"):
            g["snapshot_calls"][call]["result"] += JUNOS_INET6
    old = as_030 if platform in ("ios", "iosxe", "junos") else str
    assert {"routes": [r.columns for r in s.routes], "neighbors": [r.columns for r in s.neighbors],
            "interfaces": [r.columns for r in s.interfaces], "config": s.config.text,
            "record": rows(start)} == want
    first = tmp_path / f"{platform}-1.json"
    s.save(str(first))
    assert blank_times(old(first.read_text(encoding="utf-8"))) == blank_times(
        (GOLDEN / f"{platform}-1.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "answers-2"))
    second = tmp_path / f"{platform}-2.json"
    snapshot(d).save(str(second))
    assert blank_times(old(second.read_text(encoding="utf-8"))) == blank_times(
        (GOLDEN / f"{platform}-2.json").read_text(encoding="utf-8"))
    diff = compare(load_snapshot(str(first)), load_snapshot(str(second)))
    assert {"str": str(diff), "bool": bool(diff), "repr": repr(diff)} == g["compare"]
    for call in ("routes(s)", "routes(s, vrf=None)"):  # 7.2: unchanged by 4a and 4b
        fn = {"routes(s)": lambda: routes(s), "routes(s, vrf=None)": lambda: routes(s, vrf=None)}[call]
        assert outcome(fn) == g["snapshot_calls"][call]
    if platform == "nxos":  # 7.4: routes(nxos_snapshot, vrf="default") keeps the global table
        assert outcome(lambda: routes(s, vrf="default")) == g["snapshot_calls"]["routes(s, vrf='default')"]


# === 2: Junos, unchanged until 4c ================================================================

@pytest.mark.parametrize("d, vrf, key, expected", [
    (SW1, "BLUE", "routes(d, vrf='BLUE')", "2 routes"),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 8.3.1, DECISION 52): the two rows below
    (SW3, "BLUE", "routes(sw3, vrf='BLUE') inet.0 only", "VrfError"),
    (SW1, "NOSUCH", "routes(d, vrf='NOSUCH')", "VrfError"),
    (SW2, "BLUE", "routes(sw2, vrf='BLUE') <xnm:error>", "RuntimeError"),
])
def test_02_junos_vrf_exactly_as_today(replay: Path, d: Device, vrf: str, key: str, expected: str) -> None:
    # 90.48 4.4 (end), 4.2: on junos no proof until 4c; the answer is read as today, byte for byte
    g = golden("junos")["calls"][key]
    if expected == "VrfError":
        # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 8.3.1, DECISION 52): the golden shows
        # the 0.2.0 result (0 routes, as test 8 reads the golden of NX-OS all); 4c gives VrfError, part J1
        assert g["result"] == [] and g["record"] == [[d.name, f"show route active-path table {vrf}.inet.0 | display xml",
                                                      True, ""]]
        command = f"show route active-path table {vrf}.inet.0 | display xml"
        e = vrf_error(lambda: routes(d, vrf=vrf))
        assert str(e) == (
            f"{d.name} did not answer '{command}' with the table of the routing instance '{vrf}': the answer holds "
            f"the tables 'inet.0', 'inet6.0' and no table '{vrf}.inet.0'. A routing-instance name is case-sensitive "
            f"in Bogolang. Under --replay this answer is the saved file {saved_path(replay, d.name, command)}."
            + SHARED)
        assert (e.device, e.vrf) == (d.name, vrf)  # type: ignore[attr-defined]
        assert rows() == g["record"]
        return
    got = outcome(lambda: routes(d, vrf=vrf))
    assert got == g
    if expected == "RuntimeError":
        assert got["raises"][0] == "RuntimeError"
    else:
        assert len(got["result"]) == int(expected.split()[0])


# === 3: a proved table gives its routes ==========================================================

@pytest.mark.parametrize("platform, count", [("ios", 3), ("iosxe", 3), ("nxos", 6)])
def test_03_proved_vrf_gives_its_routes(replay: Path, platform: str, count: int) -> None:
    # 90.48 4.4: `Routing Table: BLUE` / `IP Route Table for VRF "BLUE"` proves the table
    d = BY_PLATFORM[platform]
    got = outcome(lambda: routes(d, vrf="BLUE"))
    assert got == golden(platform)["calls"]["routes(d, vrf='BLUE')"]
    assert len(got["result"]) == count and got["record"] == [[d.name, "show ip route vrf BLUE", True, ""]]


def test_03_proof_line_with_spaces_around(replay: Path) -> None:
    # 90.48 4.4: ^\s*Routing\s+Table:\s*(\S+)\s*$ with re.match on each line: leading and trailing spaces
    put(replay, "R1", "show ip route vrf BLUE", IOS_BLUE.replace("Routing Table: BLUE", "  Routing Table: BLUE  "))
    assert len(routes(R1, vrf="BLUE")) == 3


# === 4: a proved table with no route is an empty table ===========================================

IOS_EMPTY = """\
Routing Table: BLUE
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area

Gateway of last resort is not set

"""
NXOS_EMPTY = """\
IP Route Table for VRF "BLUE"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

"""
NXOS_NOT_FOUND = NXOS_EMPTY + "Route not found\n"


@pytest.mark.parametrize("d, text", [(R2, IOS_EMPTY), (R1, IOS_EMPTY), (N1, NXOS_EMPTY), (N1, NXOS_NOT_FOUND)],
                         ids=["ios", "iosxe", "nxos", "nxos-route-not-found"])
def test_04_proved_vrf_with_no_route_is_an_empty_table(replay: Path, d: Device, text: str) -> None:
    # 90.48 4.6: an empty table is an answer; a row with no network is skipped
    put(replay, d.name, "show ip route vrf BLUE", text)
    t = routes(d, vrf="BLUE")
    assert repr(t) == "RouteTable(0 routes)" and commands() == ["show ip route vrf BLUE"]


# === 5: no proof line: VrfError, part a (+ b, c) =================================================

CARET = "                         ^\n% Invalid input detected at '^' marker.\n"
LONG = "% " + "y" * 150 + "\n"
NO_PROOF: list[tuple[Device, str, str | None, str]] = [
    # (device, vrf, answer to write, or None for the golden answer; the whole expected sentence)
    (R2, "NOSUCH", None,
     "R2 has no vrf 'NOSUCH', or did not answer 'show ip route vrf NOSUCH' with its table: the answer holds no "
     "line 'Routing Table: NOSUCH'. It said: '% IP routing table NOSUCH does not exist'. vrfs(d) lists the vrfs "
     "of a device that have an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the "
     "saved file {P}."),
    (R1, "NOSUCH", None,
     "R1 has no vrf 'NOSUCH', or did not answer 'show ip route vrf NOSUCH' with its table: the answer holds no "
     "line 'Routing Table: NOSUCH'. It said: '% IP routing table NOSUCH does not exist'. vrfs(d) lists the vrfs "
     "of a device that have an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the "
     "saved file {P}."),
    (N1, "NOSUCH", None,
     "N1 has no vrf 'NOSUCH', or did not answer 'show ip route vrf NOSUCH' with its table: the answer holds no "
     "line 'IP Route Table for VRF \"NOSUCH\"'. It said: '% VRF NOSUCH not found'. vrfs(d) lists the vrfs "
     "of a device that have an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the "
     "saved file {P}."),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 15.1, DECISION 67): a refused command
    (R1, "GREEN", CARET,
     "R1 refused 'show ip route vrf GREEN': % Invalid input detected at '^' marker. The table of the vrf 'GREEN' "
     "could not be read. Under --replay this answer is the saved file {P}."),
    # changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 15.1, DECISION 67): a refused command
    (N1, "GREEN", CARET,
     "N1 refused 'show ip route vrf GREEN': % Invalid input detected at '^' marker. The table of the vrf 'GREEN' "
     "could not be read. Under --replay this answer is the saved file {P}."),
    (R2, "LONG", LONG,
     "R2 has no vrf 'LONG', or did not answer 'show ip route vrf LONG' with its table: the answer holds no "
     "line 'Routing Table: LONG'. It said: '% " + "y" * 118 + "...'. vrfs(d) lists the vrfs "
     "of a device that have an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the "
     "saved file {P}."),
    (R1, "EMPTY", "",
     "R1 has no vrf 'EMPTY', or did not answer 'show ip route vrf EMPTY' with its table: the answer holds no "
     "line 'Routing Table: EMPTY'. It said nothing. vrfs(d) lists the vrfs of a device that have an IPv4 "
     "table; a vrf name is case-sensitive. Under --replay this answer is the saved file {P}."),
    (N1, "EMPTY", "",
     "N1 has no vrf 'EMPTY', or did not answer 'show ip route vrf EMPTY' with its table: the answer holds no "
     "line 'IP Route Table for VRF \"EMPTY\"'. It said nothing. vrfs(d) lists the vrfs of a device that have "
     "an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the saved file {P}."),
    (N1, "BLANK", "\n   \n\t\n",
     "N1 has no vrf 'BLANK', or did not answer 'show ip route vrf BLANK' with its table: the answer holds no "
     "line 'IP Route Table for VRF \"BLANK\"'. It said nothing. vrfs(d) lists the vrfs of a device that have "
     "an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the saved file {P}."),
    (R1, "CARETONLY", "     ^\n  ^^ \n",
     "R1 has no vrf 'CARETONLY', or did not answer 'show ip route vrf CARETONLY' with its table: the answer "
     "holds no line 'Routing Table: CARETONLY'. It said nothing. vrfs(d) lists the vrfs of a device that have "
     "an IPv4 table; a vrf name is case-sensitive. Under --replay this answer is the saved file {P}."),
    (R2, "TEAL", IOS_GLOBAL,
     "R2 has no vrf 'TEAL', or did not answer 'show ip route vrf TEAL' with its table: the answer holds no "
     "line 'Routing Table: TEAL'. It said: 'Codes: L - local, C - connected, S - static, R - RIP, M - mobile, "
     "B - BGP'. vrfs(d) lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. "
     "Under --replay this answer is the saved file {P}."),
]


OLD_HINT = "vrfs(d) lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive."


def m38(message: str, d: Device) -> str:
    """Added 2026-12-15 (DESIGN.md 91.16, M38, D75): on ios and iosxe the hint names both families; nxos keeps it.
    The old hint must be in the expected text exactly once: nothing else is changed."""
    assert message.count(OLD_HINT) == 1
    return message if d.platform == "nxos" else message.replace(
        OLD_HINT, "vrfs(d) lists the vrfs of a device that have an IPv4 or an IPv6 table; a vrf name is case-sensitive.")


@pytest.mark.parametrize("d, vrf, text, message", NO_PROOF,
                         ids=[f"{d.platform}-{v}" for d, v, _, _ in NO_PROOF])
def test_05_no_proof_line_is_vrf_error_part_a(replay: Path, capsys: pytest.CaptureFixture[str], d: Device,
                                              vrf: str, text: str | None, message: str) -> None:
    # 90.48 4.5 a (and c under BOGO_REPLAY), 4.7: VrfError after the read, never an empty table
    command = f"show ip route vrf {vrf}"
    if text is not None:
        put(replay, d.name, command, text)
    e = vrf_error(lambda: routes(d, vrf=vrf))
    hint = OLD_HINT in message  # 2026-12-15 (91.16, M38): a refusal carries no hint
    assert str(e) == (m38(message, d) if hint else message).replace("{P}", saved_path(replay, d.name, command))
    assert (e.device, e.vrf) == (d.name, vrf)  # type: ignore[attr-defined]
    assert commands() == [command]  # 4.7: the read keeps its row
    if text == CARET:  # 4.7: a refusal mark still prints today's warning line first
        assert f"warning: {d.name} refused '{command}'" in capsys.readouterr().err


# === 6: a proof line of another VRF: part a' =====================================================

OTHER: list[tuple[Device, str, str, str]] = [
    (R1, "BLUE", IOS_BLUE.replace("Routing Table: BLUE", "Routing Table: blue"),
     "R1 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
     "'blue'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
    (R2, "BLUE", IOS_BLUE.replace("Routing Table: BLUE", "Routing Table: RED"),
     "R2 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
     "'RED'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
    (R1, "BLUE", IOS_BLUE + "\n" + IOS_BLUE.replace("Routing Table: BLUE", "Routing Table: RED"),
     "R1 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
     "'RED'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
    (N1, "BLUE", NXOS_BLUE.replace('"BLUE"', '"blue"'),
     "N1 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
     "'blue'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
    (N1, "BLUE", NXOS_BLUE.replace('"BLUE"', '"RED"'),
     "N1 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
     "'RED'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
    (N1, "BLUE", NXOS_BLUE + NXOS_BLUE.replace('"BLUE"', '"RED"'),
     "N1 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
     "'RED'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
    # contract unclear: test 5 lists "the global table" for NX-OS too, but the NX-OS global table carries
    # the header of the vrf "default", a proof line of another vrf: part a' by the words of 4.5, not part a
    (N1, "TEAL", NXOS_GLOBAL,
     "N1 did not answer 'show ip route vrf TEAL' with the table of the vrf 'TEAL': the answer is the table of "
     "'default'. A vrf name is case-sensitive. Under --replay this answer is the saved file {P}." + SHARED),
]


@pytest.mark.parametrize("d, vrf, text, message", OTHER, ids=[f"{d.platform}-{i}" for i, (d, *_) in enumerate(OTHER)])
def test_06_proof_of_another_vrf_is_vrf_error_part_a_prime(replay: Path, d: Device, vrf: str, text: str,
                                                          message: str) -> None:
    # 90.48 4.4 (every name the proof lines give must be exactly NAME), 4.5 a', c
    command = f"show ip route vrf {vrf}"
    put(replay, d.name, command, text)
    e = vrf_error(lambda: routes(d, vrf=vrf))
    assert str(e) == message.replace("{P}", saved_path(replay, d.name, command))
    assert (e.device, e.vrf) == (d.name, vrf)  # type: ignore[attr-defined]
    assert commands() == [command]


# === 7: IOS and IOS-XE, default, global, all ======================================================

HINTS: list[tuple[Device, str, str]] = [
    (R1, "default",
     "R1 has no vrf 'default', or did not answer 'show ip route vrf default' with its table: the answer holds "
     "no line 'Routing Table: default'. It said: '% IP routing table default does not exist'. vrfs(d) lists "
     "the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. The global table is read with "
     "routes(d), with no vrf. Under --replay this answer is the saved file {P}."),
    (R2, "global",
     "R2 has no vrf 'global', or did not answer 'show ip route vrf global' with its table: the answer holds "
     "no line 'Routing Table: global'. It said: '% IP routing table global does not exist'. vrfs(d) lists "
     "the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. The global table is read with "
     "routes(d), with no vrf. Under --replay this answer is the saved file {P}."),
    (R1, "all",
     "R1 has no vrf 'all', or did not answer 'show ip route vrf all' with its table: the answer holds "
     "no line 'Routing Table: all'. It said: '% IP routing table all does not exist'. vrfs(d) lists "
     "the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. vrfs(d) lists the vrfs; read "
     "each with its own name. Under --replay this answer is the saved file {P}."),
    (R2, "all",
     "R2 has no vrf 'all', or did not answer 'show ip route vrf all' with its table: the answer holds "
     "no line 'Routing Table: all'. It said: '% IP routing table all does not exist'. vrfs(d) lists "
     "the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. vrfs(d) lists the vrfs; read "
     "each with its own name. Under --replay this answer is the saved file {P}."),
]


@pytest.mark.parametrize("d, vrf, message", HINTS, ids=[f"{d.platform}-{v}" for d, v, _ in HINTS])
def test_07_default_global_all_without_proof_get_their_hint(replay: Path, d: Device, vrf: str, message: str) -> None:
    # 90.48 4.5 a then b (ios, iosxe only), then c
    command = f"show ip route vrf {vrf}"
    put(replay, d.name, command, f"% IP routing table {vrf} does not exist\n")
    e = vrf_error(lambda: routes(d, vrf=vrf))
    assert str(e) == m38(message, d).replace("{P}", saved_path(replay, d.name, command))  # 2026-12-15 (91.16, M38)
    assert (e.device, e.vrf) == (d.name, vrf)  # type: ignore[attr-defined]
    assert commands() == [command]  # nothing refused before the read


def test_07_part_b_only_for_the_exact_names(replay: Path) -> None:
    # 90.48 4.5 b: "exactly default or global", "exactly all": another case gets part a only
    command = "show ip route vrf Default"
    put(replay, "R1", command, "% IP routing table Default does not exist\n")
    e = vrf_error(lambda: routes(R1, vrf="Default"))
    assert str(e) == m38(  # 2026-12-15 (91.16, M38)
        "R1 has no vrf 'Default', or did not answer 'show ip route vrf Default' with its table: the answer holds "
        "no line 'Routing Table: Default'. It said: '% IP routing table Default does not exist'. vrfs(d) lists "
        "the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. Under --replay this answer "
        "is the saved file " + saved_path(replay, "R1", command) + ".", R1)


@pytest.mark.parametrize("d, vrf", [(R1, "default"), (R2, "global"), (R1, "all"), (R2, "all")])
def test_07_default_global_all_with_proof_give_the_routes(replay: Path, d: Device, vrf: str) -> None:
    # 90.48 4.4, 4.5 b: nothing refused before the read on ios and iosxe; a vrf of that name is read
    put(replay, d.name, f"show ip route vrf {vrf}", IOS_BLUE.replace("Routing Table: BLUE", f"Routing Table: {vrf}"))
    t = routes(d, vrf=vrf)
    assert len(t) == 3 and commands() == [f"show ip route vrf {vrf}"]


def test_07_nxos_default_reads_as_today(replay: Path) -> None:
    # 90.48 6.2: routes(d, vrf="default") on NX-OS keeps working as today (the golden)
    assert outcome(lambda: routes(N1, vrf="default")) == golden("nxos")["calls"]["routes(d, vrf='default')"]


# === 8: NX-OS vrf="all" refused before anything is sent ==========================================

def test_08_golden_of_nxos_all_mixed_two_vrfs() -> None:
    # 90.48 4.4, 13: the 0.2.0 result that 4a changes on purpose: one table with the routes of two vrfs
    g = golden("nxos")["calls"]["routes(d, vrf='all')"]
    assert len(g["result"]) == 12 and g["result"][:6] == g["result"][6:]
    assert g["record"] == [["N1", "show ip route vrf all", True, ""]]


def _check_all_refused() -> None:
    e = vrf_error(lambda: routes(N1, vrf="all"))
    assert str(e) == ALL_REFUSED
    assert (e.device, e.vrf) == ("N1", "all")  # type: ignore[attr-defined]
    assert device.record() == []


def test_08_nxos_all_refused_with_the_saved_answer_present(replay: Path) -> None:
    # 90.48 4.4, 4.10: VrfError before any session, no record row; the saved answer of 0.2.0 is present
    assert (replay / "N1" / "show_ip_route_vrf_all.txt").is_file()
    _check_all_refused()


def test_08_nxos_all_the_saved_answer_is_never_read(replay: Path) -> None:
    # 90.48 4.4: "the refusal comes before the saved answer is looked for": a folder in its place
    # would make any read fail with another error
    p = replay / "N1" / "show_ip_route_vrf_all.txt"
    p.unlink()
    p.mkdir()
    _check_all_refused()


def test_08_nxos_all_refused_before_any_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 90.48 4.1, 4.4: no BOGO_REPLAY; _Live replaced by a function that fails: it is never called
    for k in ("BOGO_REPLAY", "BOGO_SAVE_REPLAY", "BOGO_DRY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(device, "_Live", no_live)
    monkeypatch.setattr(netmiko, "ConnectHandler", no_live)
    monkeypatch.setattr(keyring, "get_password", lambda service, profile: None)
    monkeypatch.setattr("builtins.input", no_live)
    monkeypatch.setattr("getpass.getpass", no_live)
    _check_all_refused()


def test_08_nxos_ALL_is_sent_and_refused_after_the_read(replay: Path) -> None:
    # 90.48 4.4: only the exact lower-case word is refused before; "ALL" is sent, and the answer that
    # mixes two vrfs fails the proof (part a'); it shares the saved file of "all" (same slug)
    command = "show ip route vrf ALL"
    assert saved_path(replay, "N1", command) == str(replay / "N1" / "show_ip_route_vrf_all.txt")
    e = vrf_error(lambda: routes(N1, vrf="ALL"))
    assert str(e) == (
        "N1 did not answer 'show ip route vrf ALL' with the table of the vrf 'ALL': the answer is the table of "
        "'default'. A vrf name is case-sensitive. Under --replay this answer is the saved file "
        + saved_path(replay, "N1", command) + "." + SHARED)
    assert (e.device, e.vrf) == ("N1", "ALL")  # type: ignore[attr-defined]
    assert commands() == [command]


def test_08_all_after_the_name_rule_and_asa(replay: Path) -> None:
    # 90.48 4.1: the order of the checks: the ASA sentence, then the name rule, then nxos "all"
    with pytest.raises(ValueError) as e:
        routes(FW1, vrf="all")
    assert str(e.value) == "FW1 is an ASA, which has no vrf in 'show route'. Call routes() without vrf."
    assert type(e.value).__name__ == "ValueError" and device.record() == []


# === 9: part c, the path of the saved answer ======================================================

def test_09_part_c_path_from_a_relative_replay_folder(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 90.48 4.5 c: {path} is exactly str(Path(BOGO_REPLAY) / d.name / (slug + ".txt")), as given
    monkeypatch.chdir(replay.parent)
    monkeypatch.setenv("BOGO_REPLAY", "answers")
    e = vrf_error(lambda: routes(R1, vrf="NOSUCH"))
    assert str(e).endswith(" Under --replay this answer is the saved file "
                           + str(Path("answers") / "R1" / "show_ip_route_vrf_nosuch.txt") + ".")


def test_09_part_c_path_uses_the_slug(replay: Path) -> None:
    # 90.48 4.5 c, 2: the slug of "show ip route vrf red.1-x" is show_ip_route_vrf_red_1_x
    put(replay, "R2", "show ip route vrf red.1-x", "% IP routing table red.1-x does not exist\n")
    e = vrf_error(lambda: routes(R2, vrf="red.1-x"))
    assert str(e).endswith(" Under --replay this answer is the saved file "
                           + str(replay / "R2" / "show_ip_route_vrf_red_1_x.txt") + ".")


def test_09_part_c_after_a_prime_adds_the_shared_file_sentence(replay: Path) -> None:
    # 90.48 4.5 c, 10.3: BLUE and blue share one saved file; the text names the other
    put(replay, "R1", "show ip route vrf blue", IOS_BLUE.replace("Routing Table: BLUE", "Routing Table: blue"))
    assert len(routes(R1, vrf="blue")) == 3
    e = vrf_error(lambda: routes(R1, vrf="BLUE"))
    assert str(e) == (
        "R1 did not answer 'show ip route vrf BLUE' with the table of the vrf 'BLUE': the answer is the table of "
        "'blue'. A vrf name is case-sensitive. Under --replay this answer is the saved file "
        + str(replay / "R1" / "show_ip_route_vrf_blue.txt") + "." + SHARED)


# === 10: the warning at --save-replay =============================================================

def _warning(path: Path, name: str, other: str) -> str:
    return (f"warning: the saved answer {path} of the vrf '{name}' replaces the one of the vrf '{other}' written "
            f"in this run: two vrf names share one saved file when they differ only by case or by signs other "
            f"than a to z and 0 to 9. Under --replay the vrf '{other}' will then be refused.")


def _table(name: str) -> str:
    return IOS_BLUE.replace("Routing Table: BLUE", f"Routing Table: {name}")


def _warnings(err: str) -> list[str]:
    return [line for line in err.splitlines() if line.startswith("warning: the saved answer")]


def test_10_A_then_a_warns_once(live: Path, monkeypatch: pytest.MonkeyPatch,
                                capsys: pytest.CaptureFixture[str]) -> None:
    # 90.48 4.8: one table of the run, keyed on the full path; the second name warns, the file is written
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {"show ip route vrf A": _table("A"), "show ip route vrf a": _table("a")}
    assert len(routes(R1, vrf="A")) == 3
    assert _warnings(capsys.readouterr().err) == []
    assert len(routes(R1, vrf="a")) == 3
    path = save / "R1" / "show_ip_route_vrf_a.txt"
    # DESIGN.md 91.2 1b-6: the IPv6 read of the vrf gives the same warning for its own saved file
    assert _warnings(capsys.readouterr().err) == [_warning(path, "a", "A"),
                                                  _warning(save / "R1" / "show_ipv6_route_vrf_a.txt", "a", "A")]
    assert path.read_text(encoding="utf-8") == _table("a")  # still written, as today


def test_10_warning_comes_before_the_vrf_error_of_that_read(live: Path, monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    # 90.48 4.8: "printed after the read, before a VrfError of that read"; no BOGO_REPLAY: no part c
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {"show ip route vrf A": _table("A")}  # "a" gets "output of show ip route vrf a"
    routes(R1, vrf="A")
    capsys.readouterr()
    e = vrf_error(lambda: routes(R1, vrf="a"))
    assert _warnings(capsys.readouterr().err) == [_warning(save / "R1" / "show_ip_route_vrf_a.txt", "a", "A")]
    assert str(e) == m38(  # 2026-12-15 (91.16, M38)
        "R1 has no vrf 'a', or did not answer 'show ip route vrf a' with its table: the answer holds no line "
        "'Routing Table: a'. It said: 'output of show ip route vrf a'. vrfs(d) lists the vrfs of a device that "
        "have an IPv4 table; a vrf name is case-sensitive.", R1)


def test_10_BLUE_umlaut_then_BL_E_warns(live: Path, monkeypatch: pytest.MonkeyPatch,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    # 90.48 2, 4.8: BLÜE and BL-E share show_ip_route_vrf_bl_e
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {"show ip route vrf BLÜE": _table("BLÜE"), "show ip route vrf BL-E": _table("BL-E")}
    routes(R1, vrf="BLÜE")
    routes(R1, vrf="BL-E")
    # DESIGN.md 91.2 1b-6: the IPv6 read of the vrf gives the same warning for its own saved file
    assert _warnings(capsys.readouterr().err) == [_warning(save / "R1" / "show_ip_route_vrf_bl_e.txt", "BL-E", "BLÜE"),
                                                  _warning(save / "R1" / "show_ipv6_route_vrf_bl_e.txt", "BL-E", "BLÜE")]


def test_10_same_name_twice_and_two_devices_give_no_warning(live: Path, monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    # 90.48 4.8: the same name saved again gives no warning; two devices never share a path
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(live / "saved"))
    FakeConn.answers = {"show ip route vrf A": _table("A")}
    r3 = Device(name="R3", ip=IP("10.20.30.103"), platform="iosxe")
    routes(R1, vrf="A")
    routes(R1, vrf="A")
    routes(r3, vrf="A")
    assert _warnings(capsys.readouterr().err) == []
    assert (live / "saved" / "R3" / "show_ip_route_vrf_a.txt").is_file()


def test_10_no_warning_and_no_file_when_replay_is_set_too(live: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    # 90.48 2, 4.8: with BOGO_REPLAY set, nothing is written, so no warning; the second name fails a'
    replay_folder, save = live / "replay", live / "saved"
    put(replay_folder, "R1", "show ip route vrf A", _table("A"))
    monkeypatch.setenv("BOGO_REPLAY", str(replay_folder))
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    monkeypatch.setattr(device, "_Live", no_live)
    assert len(routes(R1, vrf="A")) == 3
    e = vrf_error(lambda: routes(R1, vrf="a"))
    assert _warnings(capsys.readouterr().err) == []
    assert not save.exists() or list(save.rglob("*.txt")) == []
    assert str(e) == (
        "R1 did not answer 'show ip route vrf a' with the table of the vrf 'a': the answer is the table of "
        "'A'. A vrf name is case-sensitive. Under --replay this answer is the saved file "
        + str(replay_folder / "R1" / "show_ip_route_vrf_a.txt") + "." + SHARED)


def test_10_the_saved_folder_under_replay_refuses_the_name_it_does_not_name(
        live: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 90.48 10.3: saved A then a; under --replay, A gets VrfError (a'), never the routes of a
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {"show ip route vrf A": _table("A"), "show ip route vrf a": _table("a")}
    routes(R1, vrf="A")
    routes(R1, vrf="a")
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(save))
    monkeypatch.setattr(device, "_Live", no_live)
    e = vrf_error(lambda: routes(R1, vrf="A"))
    assert str(e) == (
        "R1 did not answer 'show ip route vrf A' with the table of the vrf 'A': the answer is the table of "
        "'a'. A vrf name is case-sensitive. Under --replay this answer is the saved file "
        + str(save / "R1" / "show_ip_route_vrf_a.txt") + "." + SHARED)
    assert len(routes(R1, vrf="a")) == 3


# === 11: the kind of vrf, unchanged ===============================================================

KIND_VALUES: list[tuple[str, Any]] = [("None", None), ("''", ""), ("False", False), ("0", 0), ("1", 1), ("True", True)]


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "junos", "asa"])
@pytest.mark.parametrize("label, value", KIND_VALUES, ids=[k for k, _ in KIND_VALUES])
def test_11_kind_of_vrf_as_the_goldens(replay: Path, platform: str, label: str, value: Any) -> None:
    # 90.48 3.2, 4.3 (DECISION 27): a false value reads the global table; a true non-text keeps its error
    got = outcome(lambda: routes(BY_PLATFORM[platform], vrf=value))
    assert got == golden(platform)["calls"][f"routes(d, vrf={label})"]
    if "raises" in got:
        assert got["record"] == []  # nothing sent


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", "junos"])
def test_11_a_name_the_rule_refuses(replay: Path, platform: str) -> None:
    # 90.48 3.4: today's ValueError word for word, before any session
    with pytest.raises(ValueError) as e:
        routes(BY_PLATFORM[platform], vrf="A B")
    assert str(e.value) == "'A B' is not a vrf name: use letters, digits, '_', '-', '.' or ':'."
    assert device.record() == []


def test_11_vrf_on_asa_as_the_golden(replay: Path) -> None:
    # 90.48 4.1: today's ASA sentence, before any session
    assert outcome(lambda: routes(FW1, vrf="BLUE")) == golden("asa")["calls"]["routes(d, vrf='BLUE')"]
    assert device.record() == []


# === 12, 13: vrfs(d) ===============================================================================

def ios_vrf_line(name: str, rd: str, protocols: str, interface: str = "") -> str:
    return f"  {name:<33}{rd:<22}{protocols:<12}{interface}".rstrip() + "\n"


IOS_HEADER = "  Name                             Default RD            Protocols   Interfaces\n"
IOS_SHOW_VRF = (IOS_HEADER
                + ios_vrf_line("BLUE", "64500:1", "ipv4", "Gi0/0/2.10")
                + ios_vrf_line("Mgmt-intf", "<not set>", "ipv4,ipv6", "Gi0")
                + ios_vrf_line("RED", "64500:2", "ipv4,ipv6", "Gi0/0/2.20")
                + " " * 69 + "Gi0/0/2.21\n"
                + ios_vrf_line("V6ONLY", "64500:3", "ipv6", "Gi0/0/2.30")
                + ios_vrf_line("NOAF", "<not set>", "<not set>")
                + ios_vrf_line("__Platform_iVRF:_ID00_", "<not set>", "ipv4")
                + ios_vrf_line("GREEN", "64500:4", "ipv6,ipv4", "Gi0/0/2.40"))
NXOS_HEADER = "VRF-Name                           VRF-ID State   Reason\n"


def nxos_vrf_line(name: str, vid: str, state: str, reason: str = "--") -> str:
    return f"{name:<35}{vid:>6} {state:<7} {reason}\n"


NXOS_SHOW_VRF = (NXOS_HEADER + nxos_vrf_line("BLUE", "3", "Up") + nxos_vrf_line("default", "1", "Up")
                 + nxos_vrf_line("management", "2", "Up") + nxos_vrf_line("RED", "4", "Down", "Admin-Down")
                 + nxos_vrf_line("__internal", "5", "Up"))


@pytest.mark.parametrize("d, text, expected", [
    # changed 2026-12-15 (DESIGN.md 91.16 1f-1): the row with ipv6 alone is listed; NOAF (<not set>) is not
    (R2, IOS_SHOW_VRF, ["BLUE", "Mgmt-intf", "RED", "V6ONLY", "GREEN"]),
    (R1, IOS_SHOW_VRF, ["BLUE", "Mgmt-intf", "RED", "V6ONLY", "GREEN"]),
    (N1, NXOS_SHOW_VRF, ["BLUE", "management", "RED"]),
], ids=["ios", "iosxe", "nxos"])
def test_12_13_vrfs_lists_the_vrfs_with_an_ipv4_table(replay: Path, d: Device, text: str,
                                                     expected: list[str]) -> None:
    # 90.48 5.2, 5.3: in the order of the answer; ipv4 in protocols split on ","; never the global table,
    # never a "__" name; NX-OS: every row but default, a Down VRF listed; one read, one record row
    put(replay, d.name, "show vrf", text)
    assert built("vrfs")(d) == expected
    assert rows() == [[d.name, "show vrf", True, ""]]


@pytest.mark.parametrize("d, text", [
    (R2, ""), (R1, ""), (R2, IOS_HEADER), (R1, "\n" + IOS_HEADER + "\n\n"),
    (N1, NXOS_HEADER + nxos_vrf_line("default", "1", "Up")),
    (N1, NXOS_HEADER + nxos_vrf_line("default", "1", "Up") + nxos_vrf_line("__x", "9", "Up")),
], ids=["ios-empty", "iosxe-empty", "ios-header-only", "iosxe-header-blank-lines", "nxos-default-only",
        "nxos-default-and-own"])
def test_12_vrfs_on_a_device_with_none(replay: Path, d: Device, text: str) -> None:
    # 90.48 5.4 (DECISION 16): ios, iosxe: empty or header alone is []; nxos: default only lists nothing
    put(replay, d.name, "show vrf", text)
    assert built("vrfs")(d) == []
    assert commands() == ["show vrf"]


NO_HEADER: list[tuple[Device, str, str]] = [
    (R2, "Some other text\n",
     "R2 did not answer 'show vrf' with its list of vrfs: the answer has no header line Name, Default RD, "
     "Protocols, Interfaces. It said: 'Some other text'. On a device with no vrf, call snapshot(d) without vrfs."),
    (R1, "     ^\n" + ios_vrf_line("BLUE", "64500:1", "ipv4", "Gi0/0/2.10"),
     "R1 did not answer 'show vrf' with its list of vrfs: the answer has no header line Name, Default RD, "
     "Protocols, Interfaces. It said: 'BLUE                             64500:1               ipv4        "
     "Gi0/0/2.10'. On a device with no vrf, call snapshot(d) without vrfs."),
    (N1, nxos_vrf_line("BLUE", "3", "Up"),
     "N1 did not answer 'show vrf' with its list of vrfs: the answer has no header line VRF-Name, VRF-ID, "
     "State, Reason. It said: 'BLUE                                    3 Up      --'. On a device with no vrf, "
     "call snapshot(d) without vrfs."),
    (N1, "",
     "N1 did not answer 'show vrf' with its list of vrfs: the answer has no header line VRF-Name, VRF-ID, "
     "State, Reason. It said nothing. On a device with no vrf, call snapshot(d) without vrfs."),
]


@pytest.mark.parametrize("d, text, message", NO_HEADER, ids=["ios-text", "iosxe-caret-then-row", "nxos-row",
                                                              "nxos-empty"])
def test_12_vrfs_answer_with_no_header(replay: Path, d: Device, text: str, message: str) -> None:
    # 90.48 5.4: a wrong answer is an error, never an empty list
    put(replay, d.name, "show vrf", text)
    with pytest.raises(ValueError) as e:
        built("vrfs")(d)
    assert str(e.value) == message
    assert commands() == ["show vrf"]


@pytest.mark.parametrize("d, text", [
    (R2, "garbage before the header\n" + IOS_SHOW_VRF),
    (R1, IOS_SHOW_VRF + "this line is not a row\n"),
    (N1, NXOS_SHOW_VRF + "garbage line\n"),  # two words: not a row of the NX-OS template
], ids=["ios-garbage-before", "iosxe-garbage-after", "nxos-garbage-after"])
def test_12_vrfs_garbage_the_template_cannot_read(replay: Path, d: Device, text: str) -> None:
    # 90.48 5.4 (last point): the header is there, so the template reads, and raises today's ValueError
    put(replay, d.name, "show vrf", text)
    with pytest.raises(ValueError) as e:
        built("vrfs")(d)
    assert str(e.value).startswith(
        f"The known layout for 'show vrf' on platform {d.platform} cannot read this answer.")
    assert type(e.value).__name__ != "VrfError"


@pytest.mark.parametrize("d", [R2, R1, N1], ids=["ios", "iosxe", "nxos"])
def test_12_vrfs_refused_by_the_device(replay: Path, capsys: pytest.CaptureFixture[str], d: Device) -> None:
    # 90.48 5.4 (first point): the warning line first, then the ValueError
    put(replay, d.name, "show vrf", "% Invalid input detected at '^' marker.\n")
    with pytest.raises(ValueError) as e:
        built("vrfs")(d)
    # contract unclear: {words} of 5.4 is not defined; read here as the refusal words of the device, as in
    # today's warning line. The exact text between "': " and " Its vrfs" is therefore not asserted.
    assert re.fullmatch(rf"{d.name} refused 'show vrf': .*Invalid input detected at '\^' marker\.*\. Its vrfs could "
                        r"not be listed\. On a device with no vrf, call snapshot\(d\) without vrfs\.", str(e.value)), \
        str(e.value)
    assert type(e.value).__name__ != "VrfError"
    assert f"warning: {d.name} refused 'show vrf'" in capsys.readouterr().err


# === 14: vrfs(d) on the platforms without it ======================================================

# changed by the contract of step 4c (DESIGN.md 90.48, Step 4c 11, 6.3, DECISION 59): the junos row goes (case 45
# of tests/test_vrf_junos_independent.py takes its place); the three other sentences end "ios, iosxe, nxos, junos."
@pytest.mark.parametrize("d, message", [
    (FW1, "vrfs() does not work on platform 'asa' (FW1). Supported platforms: ios, iosxe, nxos, junos."),
    (W1, "vrfs() does not work on platform 'aireos' (W1). Supported platforms: ios, iosxe, nxos, junos."),
    (J1, "vrfs() does not work on platform 'netmiko:juniper_junos' (J1). Supported platforms: ios, iosxe, nxos, "
         "junos. A netmiko: platform gets sessions, show, run and saved outputs only."),
], ids=["asa", "aireos", "netmiko"])
def test_14_vrfs_refused_on_other_platforms(replay: Path, d: Device, message: str) -> None:
    # 90.48 5.1 (DECISION 13, 21): platforms.need, a ValueError before any session; Junos "yet", no version
    vrfs = built("vrfs")
    with pytest.raises(ValueError) as e:
        vrfs(d)
    assert str(e.value) == message and type(e.value).__name__ != "VrfError"
    assert device.record() == []


# === 15: a program's own vrfs and VrfError hide the built-in names ================================

def test_15_own_vrfs_and_vrferror_check_and_run(tmp_path: Path) -> None:
    # 90.48 11.1, rule 12.3: a name the file defines hides the built-in name; it passes and runs as before
    from conftest import build_and_run

    program = """\
edition 2027


class VrfError(Exception):
    pass


class vrfs:
    @staticmethod
    def of(n: int) -> list[str]:
        return ["own"] * n


class Main:
    @staticmethod
    def main(args: list[str]) -> None:
        names: list[str] = vrfs.of(2)
        try:
            raise VrfError("mine")
        except VrfError as e:
            print(names, str(e), isinstance(e, ValueError))
"""
    p = build_and_run(tmp_path, {"main.bogo": program})
    assert p.returncode == 0, p.stderr
    assert p.stdout.splitlines() == ["['own', 'own'] mine False"]


# === 16: the conformance case f122 ================================================================

def test_16_conformance_case_f122_exists_and_passes() -> None:
    # 90.48 4.9 (DECISION 31): the case that binds the second safety exception of rule 12.2
    case, saved = REPO / CONFORMANCE_CASE, REPO / CONFORMANCE_SAVED
    assert case.is_file(), f"{CONFORMANCE_CASE} does not exist: step 4a is not built"
    assert saved.is_file(), f"{CONFORMANCE_SAVED} does not exist"
    assert saved.read_text(encoding="utf-8").splitlines() == ["% IP routing table NOSUCH does not exist"]
    text = case.read_text(encoding="utf-8")
    head = text.split("edition", 1)[0]
    assert "# rule: 12.2" in head.splitlines() and "# with: vrf_not_proved" in head.splitlines()
    expects = [line for line in head.splitlines() if line.startswith("# expect: prints ")]
    for word in ("VrfError", "True", "NOSUCH"):
        assert any(word in line for line in expects), (word, expects)
    assert 'name="lab-r1"' in text and "ip=127.0.0.1" in text and 'platform="iosxe"' in text
    assert re.search(r'routes\(\s*\w+\s*,\s*vrf="NOSUCH"\s*\)', text)
    r = subprocess.run([sys.executable, "-m", "pytest", "tests/test_conformance.py", "-q", "-p", "no:cacheprovider",
                        "-k", "f122_routes_vrf_not_proved"], cwd=REPO, capture_output=True, text=True, timeout=600)
    assert "1 passed" in r.stdout and r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
