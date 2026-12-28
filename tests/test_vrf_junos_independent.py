"""Independent tests of step 4c of part 4 of 0.3.0 (VRF on Junos, and two message corrections).

Written from the contract only (DESIGN.md 90.48, the block "Step 4c: VRF on Junos, routing instances",
and the parts of 90.48 it refers to), by a worker who never read the implementation. The builder of
step 4c may not edit this file: a disagreement goes to the orchestrator with both readings.

Two kinds of test:
- COMPATIBILITY (names start with test_c_): what must stay as Bogolang does at 682d90d. They pass
  before and after 4c. Cases 25 to 29, and the rows of the new cases whose result 4c keeps (a proved
  table gives the rows of today, 5.3; the pinned LONG case of 15.2).
- NEW BEHAVIOUR of 4c (every other test): the proof of 5, the sentences J1, J2, J3, J-b, c, d,
  VrfError(ValueError, RuntimeError), vrfs(d) on Junos, snapshot(d, vrfs=[...]) on Junos, the Junos
  warning at --save-replay, the platform sentences, and the two message corrections of 15. They fail
  before 4c, for the reason given in each failure.

Each test names its case number of the table of "Step 4c, 11.". Nothing is contacted: saved answers
under BOGO_REPLAY, or a fake netmiko.ConnectHandler (the seam of tests/test_platforms.py). The device of
the lab is lab-sw1, platform junos, address 127.0.0.1. The fixtures F1 to F13 are in
tests/junos_real/vrf ("Step 4c, 12."). The sentences expected are written out in full; only the path
of a saved answer, which depends on the temporary folder, is filled in at run time.
"""
from __future__ import annotations

import importlib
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

from bogolang import device, platforms
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import routes
from bogolang.snapshot import compare, load_snapshot, snapshot

# --- what the contract leaves to the builder, or names by path: one line each to change ------------
PRELUDE = "bogolang.prelude"          # 90.48 3.1: vrfs and VrfError are built-in names of the prelude
VRFS_HOME = "bogolang.routes"         # 90.48 3.1: vrfs lives in routes.py
CONFORMANCE_CASE = "conformance/09_builtins/f123_routes_instance_other_case.bogo"  # 8.2
CONFORMANCE_SAVED = ("conformance/_with/instance_other_case/saved/lab-sw1/"
                     "show_route_active_path_table_bogo_a_inet_0_display_xml.txt")  # 8.2
NOT_READABLE = r"the answer is not readable XML \(.+\)"  # 6.4.2: {e} is Python's parser message, a pattern
# ------------------------------------------------------------------------------------------------

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
GOLDEN = TESTS / "vrf_golden"
REAL = TESTS / "junos_real"
VRF = REAL / "vrf"

LAB = Device(name="lab-sw1", ip=IP("127.0.0.1"), platform="junos")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
SW2 = Device(name="sw2", ip=IP("192.0.2.15"), platform="junos")
SW3 = Device(name="sw3", ip=IP("192.0.2.16"), platform="junos")
R1 = Device(name="R1", ip=IP("10.20.30.101"), platform="iosxe")
N1 = Device(name="N1", ip=IP("10.20.30.5"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("10.20.40.1"), platform="asa")
W1 = Device(name="W1", ip=IP("10.20.30.6"), platform="aireos")
J1 = Device(name="J1", ip=IP("10.20.30.7"), platform="netmiko:juniper_junos")

ROUTES = "show route active-path | display xml"
LLDP = "show lldp neighbors detail | display xml"
TERSE = "show interfaces terse | display xml"
CONFIG = "show configuration"
INSTANCE = "show route instance | display xml"


def F(name: str) -> str:
    return (VRF / name).read_text(encoding="utf-8")


F1 = F("global_with_instances.txt")
F2 = F("table_BOGO-A.txt")
F3 = F("table_BOGO-B.txt")
F4 = F("table_juniper_private2.txt")
F5 = F("table_bogo-a_other_case.txt")
F6 = F("table_mgmt_junos_empty.txt")
F7 = F("table_NOPE-X_error.txt")
F8 = F("table_BOGO_two_tables.txt")
F9 = F("instance.txt")
F10 = F("instance_BOGO_no_master.txt")
F11 = F("instance_NOPE-X_empty.txt")
F12 = F("table_master_error.txt")
F13 = F("table_juniper_private4_empty.txt")

ROUTES_A = ["Direct 192.0.2.129/32 is directly connected, lo0.1", "Static 203.0.113.128/25 discards the traffic"]
ROUTES_B = ["Local 192.0.2.137/32 rejects the traffic: the sender is told it cannot be reached"]

SHARED = (" Two vrf names share one saved file when they differ only by case or by signs other than a to z "
          "and 0 to 9.")  # 90.48 4.5 c
RETURNED = " snapshot() returned nothing."  # 90.48 4.5 d
TAKE_BOTH = " A name typed wrong, or a vrf removed since the list was made, is not read: take both pictures with vrfs=vrfs(d)."
GLOBAL_HINT = " The global table is read with routes(d), with no vrf."  # J-b, 90.48 4.5 b
NAME_RULE = "'{name}' is not a vrf name: use letters, digits, '_', '-', '.' or ':'."  # 90.48 3.4
MASTER_IN_SNAPSHOT = ("snapshot: on junos the routing instance 'master' holds the global table, inet.0, which "
                      "every snapshot already holds. Leave it out of vrfs.")  # 7.2
SAID_NOPE = "No routing tables matching specification"

# 5.7, the two examples of the contract, word for word (live, no snapshot)
EXAMPLE_J1 = (
    "lab-sw1 did not answer 'show route active-path table bogo-a.inet.0 | display xml' with the table of the "
    "routing instance 'bogo-a': the answer holds the table 'BOGO-A.inet.0' and no table 'bogo-a.inet.0'. A "
    "routing-instance name is case-sensitive in Bogolang. Junos matched the name in other letters: the instance "
    "is 'BOGO-A'. To read it, write routes(d, vrf=\"BOGO-A\").")
EXAMPLE_J3 = (
    "lab-sw1 has no routing instance 'NOPE-X' with an IPv4 table, or did not answer 'show route active-path table "
    "NOPE-X.inet.0 | display xml' with its table: the answer is an error, not a table. It said: 'No routing tables "
    "matching specification'. vrfs(d) lists the routing instances that have an IPv4 or an IPv6 table.")  # changed 2026-12-15 (DESIGN.md 91.16, M38): the hint names both families


# --- the sentences of 5.6, from parts --------------------------------------------------------------

def tcmd(name: str) -> str:
    """4: the command of routes(d, vrf=NAME) on junos."""
    return f"show route active-path table {name}.inet.0 | display xml"


def j1(dev: str, name: str, tables: list[str], hint: str = "") -> str:
    held = f"the table '{tables[0]}'" if len(tables) == 1 else "the tables " + ", ".join(f"'{t}'" for t in tables)
    s = (f"{dev} did not answer '{tcmd(name)}' with the table of the routing instance '{name}': the answer holds "
         f"{held} and no table '{name}.inet.0'. A routing-instance name is case-sensitive in Bogolang.")
    if hint:
        s += (f" Junos matched the name in other letters: the instance is '{hint}'. To read it, write "
              f"routes(d, vrf=\"{hint}\").")
    return s


def j2(dev: str, name: str) -> str:
    return (f"{dev} answered '{tcmd(name)}' with no table '{name}.inet.0' and no error: the routing instance "
            f"'{name}' may exist with no IPv4 table, or with one that holds no route now. vrfs(d) lists the routing "
            f"instances that have an IPv4 or an IPv6 table.")  # changed 2026-12-15 (DESIGN.md 91.16, M38): the hint names both families


def j3(dev: str, name: str, words: str | None = SAID_NOPE) -> str:
    said = "It said nothing." if words is None else f"It said: '{words}'."
    return (f"{dev} has no routing instance '{name}' with an IPv4 table, or did not answer '{tcmd(name)}' with its "
            f"table: the answer is an error, not a table. {said} vrfs(d) lists the routing instances that have an "
            f"IPv4 or an IPv6 table.")  # changed 2026-12-15 (DESIGN.md 91.16, M38): the hint names both families


def m34_none(root: Path | str, dev: str, name: str) -> str:
    """Added 2026-12-15 (DESIGN.md 91.16, 1f-3, M34): after J2 the IPv6 proof is sent; under --replay a folder with no
    saved answer for it."""
    c6 = f"show route active-path table {name}.inet6.0 | display xml"
    return (f" Nor does the answer to '{c6}' hold the table '{name}.inet6.0': there is no saved answer for it under "
            f"--replay (the file needed is {saved_path(root, dev, c6)}).")


def part_c(root: Path | str, dev: str, command: str) -> str:
    return f" Under --replay this answer is the saved file {saved_path(root, dev, command)}."


def warning(path: Path, name: str, other: str) -> str:
    """9.2: 90.48 4.8 word for word, with "may then be refused" on junos."""
    return (f"warning: the saved answer {path} of the vrf '{name}' replaces the one of the vrf '{other}' written "
            f"in this run: two vrf names share one saved file when they differ only by case or by signs other "
            f"than a to z and 0 to 9. Under --replay the vrf '{other}' may then be refused.")


def test_c_5_7_sentence_builders_give_the_examples() -> None:
    # 5.7: the parts above give the two examples of the contract, word for word (a check of this file)
    assert j1("lab-sw1", "bogo-a", ["BOGO-A.inet.0"], hint="BOGO-A") == EXAMPLE_J1
    assert j3("lab-sw1", "NOPE-X") == EXAMPLE_J3


# --- helpers (the seams of tests/test_vrf_independent.py) ------------------------------------------

def slug(command: str) -> str:
    """The slug rule, by the words of 90.48 section 2 (not by calling device._slug)."""
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def put(root: Path, name: str, command: str, text: str) -> Path:
    (root / name).mkdir(parents=True, exist_ok=True)
    p = root / name / f"{slug(command)}.txt"
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


def saved_path(root: Path | str, name: str, command: str) -> str:
    """90.48 4.5 c: str(Path(BOGO_REPLAY) / d.name / (slug + ".txt"))."""
    return str(Path(root) / name / (slug(command) + ".txt"))


def built(name: str) -> Any:
    value = getattr(importlib.import_module(PRELUDE), name, None)
    if value is None:
        pytest.fail(f"{name} is not a built-in name of the prelude (DESIGN.md 90.48 3.1)")
    return value


def vrfs(d: Device) -> Any:
    return built("vrfs")(d)


def vrf_error(fn: Callable[[], Any]) -> BaseException:
    """Run fn, which must raise VrfError (a ValueError); say what it did instead. Its second base,
    RuntimeError (3.2), is checked by test_3_2 and test_36 only, so that the other tests fail on their own
    point."""
    try:
        got = fn()
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ != "VrfError":
            pytest.fail(f"expected VrfError, got {type(e).__name__}: {e}")
        assert isinstance(e, built("VrfError")) and isinstance(e, ValueError)
        return e
    pytest.fail(f"expected VrfError, the call returned {got!r}")


def value_error(fn: Callable[[], Any]) -> BaseException:
    """Run fn, which must raise a ValueError that is neither a VrfError nor a RuntimeError (6.4)."""
    try:
        got = fn()
    except Exception as e:  # noqa: BLE001
        assert isinstance(e, ValueError), f"expected ValueError, got {type(e).__name__}: {e}"
        assert type(e).__name__ != "VrfError" and not isinstance(e, RuntimeError), f"{type(e).__mro__}: {e}"
        return e
    pytest.fail(f"expected ValueError, the call returned {got!r}")


def rows(start: int = 0) -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()[start:]]


def commands() -> list[str]:
    return [e.command for e in device.record()]


def oks() -> list[bool]:
    return [e.ok for e in device.record()]


def route_list(t: Any) -> list[list[Any]]:
    return [[str(r.net), r.protocol, str(r.next_hop), r.interface, r.distance, r.metric] for r in t]


def strs(t: Any) -> list[str]:
    return [str(r) for r in t]


def outcome(fn: Callable[[], Any], shape: Callable[[Any], Any] = route_list) -> dict[str, Any]:
    """The shape of the goldens: result or raises, then the record rows the call added."""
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
    return _TIME.sub(r'\1""\2', text)


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def lab_answers() -> dict[str, str]:
    """The answers of a snapshot of lab-sw1: F1 for the global routes, tests/junos_real for the rest."""
    return {ROUTES: F1,
            LLDP: (REAL / "show_lldp_neighbors_display_xml.txt").read_text(encoding="utf-8"),
            TERSE: (REAL / "show_interfaces_terse_display_xml.txt").read_text(encoding="utf-8"),
            CONFIG: (REAL / "show_configuration.txt").read_text(encoding="utf-8")}


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the golden answers and the lab answers of lab-sw1, in BOGO_REPLAY; nothing live."""
    folder = tmp_path / "answers"
    shutil.copytree(GOLDEN / "answers", folder)
    shutil.copytree(GOLDEN / "answers-2", tmp_path / "answers-2")
    for command, text in lab_answers().items():
        put(folder, "lab-sw1", command, text)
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
    """The live seam of 90.48 13: no BOGO_REPLAY, a fake ConnectHandler, a replaced keyring."""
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


def _warnings(err: str, vrf: str = "") -> list[str]:
    # Changed on 2026-12-14 by DESIGN.md 91.10 1c-4: a proved instance now sends its IPv6 command, and the fake
    # session of these tests has no answer for it, so one M33 line follows; it is not the warning of 90.48 4.8.
    # Only the M33 line of the vrf named here is left out, in its VRF form (91.11 R3): any other M33 line stays.
    m33 = f"warning: lab-sw1: the IPv6 routing table of the vrf '{vrf}' was not read: "
    return [line for line in err.splitlines() if line.startswith("warning:") and not (vrf and line.startswith(m33))]


def _flat(text: str | None) -> str:
    return " ".join((text or "").split())


# === 3.2, 6.5, 10: the bases of VrfError and the docstrings ========================================

def test_3_2_vrferror_is_a_valueerror_and_a_runtimeerror() -> None:
    # 3.2 (DECISION 54): class VrfError(ValueError, RuntimeError); its docstring gains one sentence
    VrfError = built("VrfError")
    assert VrfError.__bases__ == (ValueError, RuntimeError), VrfError.__bases__
    doc = _flat(VrfError.__doc__)
    assert "A ValueError, so a program that caught a ValueError still does." in doc
    assert ("A RuntimeError too, so a program that caught the RuntimeError of 0.2.0 for a Junos routing instance "
            "that does not exist still does.") in doc


def test_6_5_and_10_docstrings() -> None:
    # 6.5, 10.2, 10.3: the docstrings of vrfs, routes and snapshot
    v = _flat(getattr(importlib.import_module(VRFS_HOME), "vrfs").__doc__)
    # changed 2026-12-15 (DESIGN.md 91.16 1f-1): both families
    assert v.startswith("The names of the VRFs of a device that have an IPv4 or an IPv6 table.")
    assert "On junos, the routing instances that have a table NAME.inet.0 or NAME.inet6.0, never master." in v
    r = _flat(routes.__doc__)
    assert "vrf names a VRF; on Junos the table NAME.inet.0." in r
    assert "The answer must prove the table of that vrf, else VrfError." in r
    s = _flat(snapshot.__doc__)
    assert "on ios, iosxe, nxos and junos" in s and "on ios, iosxe and nxos" not in s


# === 25 to 29: must stay as today ====================================================================

KIND_VALUES: list[tuple[str, Any]] = [("None", None), ("''", ""), ("False", False), ("0", 0), ("1", 1), ("True", True)]


def test_c_25_junos_goldens_of_tests_1_11_17(replay: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 25 (5.9, 7.3, DECISION 64): routes(d), vrf None, "", False, 0, 1, True, snapshot(d), save, compare on
    # junos: equal to tests/vrf_golden/junos*.json, time fields left out
    g = golden("junos")
    assert outcome(lambda: routes(SW1)) == g["calls"]["routes(d)"]
    for label, value in KIND_VALUES:
        assert outcome(lambda: routes(SW1, vrf=value)) == g["calls"][f"routes(d, vrf={label})"], label
    start = len(device.record())
    s = snapshot(SW1)
    # changed 2026-12-14 (DESIGN.md 91.10 step 1f-a, X168; the goldens are never made again, the changes are written
    # here by hand): the snapshot reads IPv6 whole from the answers it already reads: the two inet6.0 rows after the
    # IPv4 ones (1f-6), ipv6_address on every interface row (1d-b), mgmt_addresses on every neighbour row (1e-5), the
    # ~ line names the IPv6 addresses (1f-13); the file is of version 3 (1f-8), the golden file once as_030 takes out
    # what 1f-a adds
    want = g["snapshot"]
    want["routes"] = want["routes"] + [want["routes"][0]] * 2
    want["neighbors"] = [c + ["mgmt_addresses"] for c in want["neighbors"]]
    want["interfaces"] = [c + ["ipv6_address"] for c in want["interfaces"]]
    g["compare"]["str"] = "Interfaces\n  ~ ge-0/0/3:  up/down ipv6 none, now  up/up ipv6 none"
    assert {"routes": [r.columns for r in s.routes], "neighbors": [r.columns for r in s.neighbors],
            "interfaces": [r.columns for r in s.interfaces], "config": s.config.text,
            "record": rows(start)} == want
    first, second = tmp_path / "junos-1.json", tmp_path / "junos-2.json"
    s.save(str(first))
    assert blank_times(as_030(first.read_text(encoding="utf-8"))) == blank_times(
        (GOLDEN / "junos-1.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path / "answers-2"))
    snapshot(SW1).save(str(second))
    assert blank_times(as_030(second.read_text(encoding="utf-8"))) == blank_times(
        (GOLDEN / "junos-2.json").read_text(encoding="utf-8"))
    diff = compare(load_snapshot(str(first)), load_snapshot(str(second)))
    assert {"str": str(diff), "bool": bool(diff), "repr": repr(diff)} == g["compare"]


def test_c_26_global_table_of_lab_sw1_keeps_inet0_only(replay: Path, tmp_path: Path) -> None:
    # 26 (5.9, 7.3): F1 holds inet.0, BOGO-A.inet.0, BOGO-B.inet.0, inet6.0; routes(d) and snapshot(d) keep
    # the 7 routes of inet.0, in the order of the golden of sw1; s.vrfs == []; the file is version 1
    g = golden("junos")
    t = routes(LAB)
    assert route_list(t) == g["calls"]["routes(d)"]["result"]
    nets = {r[0] for r in route_list(t)}
    assert not nets & {"192.0.2.129/32", "203.0.113.128/25", "192.0.2.137/32"}
    assert rows() == [["lab-sw1", ROUTES, True, ""]]
    start = len(device.record())
    s = snapshot(LAB)
    # changed 2026-12-14 (DESIGN.md 91.10 1f-6, 1f-8, X168): since 1f-a the snapshot holds the 2 inet6.0 rows too, and
    # its file is of version 3
    assert route_list(routes(s)) == g["calls"]["routes(d)"]["result"]
    assert s.vrfs == []
    assert rows(start) == [["lab-sw1", c, ok, e] for _, c, ok, e in g["snapshot"]["record"]]
    f = tmp_path / "lab.json"
    s.save(str(f))
    saved = json.loads(f.read_text(encoding="utf-8"))
    assert saved["version"] == 3 and saved["families"] == [4, 6] and "vrfs" not in saved


def test_c_27_blue_on_the_golden_answer(replay: Path) -> None:
    # 27: BLUE.inet.0 and BLUE.inet6.0: the 2 routes of the golden, record row equal (proved)
    assert outcome(lambda: routes(SW1, vrf="BLUE")) == golden("junos")["calls"]["routes(d, vrf='BLUE')"]


_REAL_ROUTES = (REAL / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8")
_BLUE = tcmd("BLUE")
NOT_ASKED: list[tuple[str, str, bool]] = [
    # (answer, today's RuntimeError word for word, the record row ok) from tests/test_junos_readers.py
    ("error: could not open 'messages': Permission denied\n",
     f"sw1 did not answer '{_BLUE}' as asked: it said 'error: could not open 'messages': Permission denied'.", False),
    ("                              ^\nsyntax error, expecting <command>.\n",
     f"sw1 did not answer '{_BLUE}' as asked: it said 'syntax error, expecting <command>.'.", False),
    ("", f"sw1 did not answer '{_BLUE}' as asked: the answer is not complete XML.", True),
    ("output in plain text\n", f"sw1 did not answer '{_BLUE}' as asked: the answer is not complete XML.", True),
    (_REAL_ROUTES[:len(_REAL_ROUTES) // 2], f"sw1 did not answer '{_BLUE}' as asked: the answer is not complete XML.",
     True),
    (_REAL_ROUTES.replace("<route-table>", "<route-table", 1),
     f"sw1 did not answer '{_BLUE}' as asked: the answer is not readable XML (not well-formed (invalid token): "
     "line 5, column 12).", True),
]


def test_c_28_xnm_error_golden_stays_a_runtimeerror(replay: Path) -> None:
    # 28 (5.2.1): the golden <xnm:error> answer: today's RuntimeError, word for word, ".'." included
    got = outcome(lambda: routes(SW2, vrf="BLUE"))
    assert got == golden("junos")["calls"]["routes(sw2, vrf='BLUE') <xnm:error>"]
    assert got["raises"][0] == "RuntimeError" and got["raises"][1].endswith("does not exist'.")


@pytest.mark.parametrize("answer, message, ok", NOT_ASKED,
                         ids=["refusal", "caret-syntax", "empty", "plain", "cut", "unreadable"])
def test_c_28_answers_not_the_xml_asked_stay_runtimeerror(replay: Path, answer: str, message: str,
                                                          ok: bool) -> None:
    # 28 (5.2.1): today's RuntimeError, word for word; type(e).__name__ == "RuntimeError", not VrfError
    put(replay, "sw1", _BLUE, answer)
    with pytest.raises(RuntimeError) as e:
        routes(SW1, vrf="BLUE")
    assert type(e.value).__name__ == "RuntimeError"
    assert str(e.value) == message
    assert [r[:3] for r in rows()] == [["sw1", _BLUE, ok]]


def test_c_29_no_route_information_and_no_route_table_error(replay: Path) -> None:
    # 29 (5.2.4): <lldp-neighbors-information/> only: today's RuntimeError, word for word
    put(replay, "lab-sw1", tcmd("BOGO-A"),
        "<rpc-reply xmlns:junos=\"http://xml.juniper.net/junos/26.2R1.7/junos\">\n"
        "    <lldp-neighbors-information/>\n</rpc-reply>\n")
    with pytest.raises(RuntimeError) as e:
        routes(LAB, vrf="BOGO-A")
    assert type(e.value).__name__ == "RuntimeError"
    assert str(e.value) == (f"lab-sw1 did not answer '{tcmd('BOGO-A')}' as asked: the answer has no "
                            "<route-information>.")


# === 30 to 32: a proved table (the rows are today's, 5.3: these pass before and after 4c) ===========

def test_c_30_proved_tables_of_the_lab(replay: Path) -> None:
    # 30 (5.3, DECISION 51): BOGO-A on F2, BOGO-B on F3
    put(replay, "lab-sw1", tcmd("BOGO-A"), F2)
    put(replay, "lab-sw1", tcmd("BOGO-B"), F3)
    assert strs(routes(LAB, vrf="BOGO-A")) == ROUTES_A
    assert strs(routes(LAB, vrf="BOGO-B")) == ROUTES_B
    assert rows() == [["lab-sw1", tcmd("BOGO-A"), True, ""], ["lab-sw1", tcmd("BOGO-B"), True, ""]]


def test_c_31_table_with_hidden_routes_only_is_an_empty_table(replay: Path) -> None:
    # 31 (5.3): a proved table with no <rt> is RouteTable(0 routes), no error
    put(replay, "lab-sw1", tcmd("__juniper_private2__"), F4)
    assert repr(routes(LAB, vrf="__juniper_private2__")) == "RouteTable(0 routes)"


@pytest.mark.parametrize("name, expected", [("BOGO-A", ROUTES_A), ("BOGO-B", ROUTES_B)])
def test_c_32_only_the_routes_of_the_exact_table(replay: Path, name: str, expected: list[str]) -> None:
    # 32 (5.3): F8 holds BOGO-A.inet.0 then BOGO-B.inet.0; other tables in the answer are left out
    put(replay, "lab-sw1", tcmd(name), F8)
    assert strs(routes(LAB, vrf=name)) == expected


# === 33, 34: J1 ========================================================================================

def test_33_other_letters_under_replay(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 33 (5.3, 5.6 J1 with the hint, c with the shared-file sentence, DECISION 52)
    put(replay, "lab-sw1", tcmd("bogo-a"), F5)
    e = vrf_error(lambda: routes(LAB, vrf="bogo-a"))
    assert str(e) == EXAMPLE_J1 + part_c(replay, "lab-sw1", tcmd("bogo-a")) + SHARED
    assert (e.device, e.vrf) == ("lab-sw1", "bogo-a")  # type: ignore[attr-defined]
    assert rows() == [["lab-sw1", tcmd("bogo-a"), True, ""]]
    assert _warnings(capsys.readouterr().err) == []


def test_33_other_letters_live(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 33, 5.7: live, no snapshot: exactly the example of 5.7
    FakeConn.answers = {tcmd("bogo-a"): F5}
    e = vrf_error(lambda: routes(LAB, vrf="bogo-a"))
    assert str(e) == EXAMPLE_J1
    assert (e.device, e.vrf) == ("lab-sw1", "bogo-a")  # type: ignore[attr-defined]
    assert rows() == [["lab-sw1", tcmd("bogo-a"), True, ""]]
    assert _warnings(capsys.readouterr().err) == []


@pytest.mark.parametrize("d, name, answer, tables", [
    (SW3, "BLUE", None, ["inet.0", "inet6.0"]),
    (SW1, "NOSUCH", None, ["inet.0", "inet6.0"]),
    (LAB, "BOGO-C", F2, ["BOGO-A.inet.0"]),
], ids=["sw3-global-as-BLUE", "sw1-global-as-NOSUCH", "F2-as-BOGO-C"])
def test_34_j1_with_no_hint(replay: Path, d: Device, name: str, answer: str | None, tables: list[str]) -> None:
    # 34 (5.6 J1): the tables of the answer named, in order, each once; no "Junos matched" sentence
    if answer is not None:
        put(replay, d.name, tcmd(name), answer)
    e = vrf_error(lambda: routes(d, vrf=name))
    assert str(e) == j1(d.name, name, tables) + part_c(replay, d.name, tcmd(name)) + SHARED
    assert "Junos matched" not in str(e)
    assert (e.device, e.vrf) == (d.name, name)  # type: ignore[attr-defined]


def test_34_each_table_name_once_in_the_order_of_the_answer(replay: Path) -> None:
    # 5.6 J1: "each name once, in the order of the answer"; the hint names the first name that matches
    text = F8.replace("BOGO-B.inet.0", "BOGO-A.inet.0").replace("</route-information>", (
        "    <route-table><table-name>Bogo-X.inet.0</table-name></route-table>\n"
        "        <route-table><table-name>BOGO-X.inet.0</table-name></route-table>\n"
        "    </route-information>"))
    put(replay, "lab-sw1", tcmd("bogo-x"), text)
    e = vrf_error(lambda: routes(LAB, vrf="bogo-x"))
    assert str(e) == (j1("lab-sw1", "bogo-x", ["BOGO-A.inet.0", "Bogo-X.inet.0", "BOGO-X.inet.0"], hint="Bogo-X")
                      + part_c(replay, "lab-sw1", tcmd("bogo-x")) + SHARED)


# === 35 to 38: J2, J3, J-b ===========================================================================

@pytest.mark.parametrize("name, answer", [("mgmt_junos", F6), ("__juniper_private4__", F13)])
def test_35_no_table_is_j2(replay: Path, name: str, answer: str) -> None:
    # 35 (5.3, 5.6 J2, DECISION 53): an empty <route-information>: VrfError, never an empty table
    put(replay, "lab-sw1", tcmd(name), answer)
    e = vrf_error(lambda: routes(LAB, vrf=name))
    assert str(e) == j2("lab-sw1", name) + part_c(replay, "lab-sw1", tcmd(name)) + m34_none(replay, "lab-sw1", name)  # 2026-12-15 (91.16, 1f-3): J2 sends the IPv6 proof
    assert (e.device, e.vrf) == ("lab-sw1", name)  # type: ignore[attr-defined]
    assert rows() == [["lab-sw1", tcmd(name), True, ""]]


@pytest.mark.parametrize("name", ["NOPE-X", "BOGO"])
def test_36_route_table_error_is_j3(replay: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    # 36 (5.5, 5.6 J3, DECISION 54): a VrfError that is also a RuntimeError; record ok; no warning
    put(replay, "lab-sw1", tcmd(name), F7)
    e = vrf_error(lambda: routes(LAB, vrf=name))
    assert str(e) == j3("lab-sw1", name) + part_c(replay, "lab-sw1", tcmd(name))
    if name == "NOPE-X":
        assert str(e).startswith(EXAMPLE_J3)
    assert isinstance(e, ValueError) and isinstance(e, RuntimeError) and type(e).__name__ == "VrfError"
    assert (e.device, e.vrf) == ("lab-sw1", name)  # type: ignore[attr-defined]
    assert rows() == [["lab-sw1", tcmd(name), True, ""]]
    assert _warnings(capsys.readouterr().err) == []


def test_36_the_runtimeerror_catch_of_0_2_0_still_catches(replay: Path) -> None:
    # 8.3.3: "a program that caught RuntimeError still does"
    put(replay, "lab-sw1", tcmd("NOPE-X"), F7)
    try:
        routes(LAB, vrf="NOPE-X")
    except RuntimeError as e:
        assert type(e).__name__ == "VrfError", f"{type(e).__name__}: {e}"
    else:
        pytest.fail("no error")


_ERROR_STR = "<route-table-error-str>No routing tables matching specification.</route-table-error-str>"


@pytest.mark.parametrize("text, words", [
    (F7.replace(_ERROR_STR, "<route-table-error-str></route-table-error-str>"), None),
    (F7.replace(_ERROR_STR, "<route-table-error-str/>"), None),
    (F7.replace(_ERROR_STR, "<route-table-error-str>   </route-table-error-str>"), None),
    (F7.replace("        " + _ERROR_STR + "\n", ""), None),
    (F7.replace("specification.<", "specification..<"), SAID_NOPE),
    (F7.replace("No routing tables matching specification.", "  No routing tables matching specification.  "),
     SAID_NOPE),
    (F7.replace("No routing tables matching specification.", "No routing tables\nmatching specification."),
     "No routing tables\nmatching specification"),
], ids=["empty", "empty-tag", "spaces-only", "missing", "two-stops", "spaces-at-both-ends", "line-break"])
def test_37_the_quoted_words_of_j3(replay: Path, text: str, words: str | None) -> None:
    # 37 (5.6 J3, DECISION 66): spaces at both ends removed, then every trailing full stop; an inner line
    # break kept; empty or missing: "It said nothing."
    assert text != F7
    put(replay, "lab-sw1", tcmd("NOPE-X"), text)
    e = vrf_error(lambda: routes(LAB, vrf="NOPE-X"))
    assert str(e) == j3("lab-sw1", "NOPE-X", words) + part_c(replay, "lab-sw1", tcmd("NOPE-X"))
    assert ".'." not in str(e)


@pytest.mark.parametrize("name, answer, sentence", [
    ("master", F12, "j3"), ("default", F7, "j3"), ("global", F7, "j3"),
    ("default", F6, "j2"), ("global", F6, "j2"),
], ids=["master-F12", "default-F7", "global-F7", "default-F6", "global-F6"])
def test_38_global_table_hint(replay: Path, name: str, answer: str, sentence: str) -> None:
    # 38 (3.4, 5.6 J-b, DECISION 56): sent, not refused before; after J2 or J3 the hint, then part c
    put(replay, "lab-sw1", tcmd(name), answer)
    e = vrf_error(lambda: routes(LAB, vrf=name))
    first = j3("lab-sw1", name) if sentence == "j3" else j2("lab-sw1", name)
    assert str(e) == first + GLOBAL_HINT + part_c(replay, "lab-sw1", tcmd(name))
    assert commands() == [tcmd(name)]


@pytest.mark.parametrize("name", ["Master", "all", "ALL"])
def test_38_no_hint_for_other_names(replay: Path, name: str) -> None:
    # 38 (5.6 J-b "exactly master, default or global"; 3.3: all is sent on junos, not refused before)
    put(replay, "lab-sw1", tcmd(name), F7)
    e = vrf_error(lambda: routes(LAB, vrf=name))
    assert str(e) == j3("lab-sw1", name) + part_c(replay, "lab-sw1", tcmd(name))
    assert rows() == [["lab-sw1", tcmd(name), True, ""]]


def test_38_no_hint_after_j1(replay: Path) -> None:
    # 5.6 J-b: after J2 or J3 only
    put(replay, "lab-sw1", tcmd("master"), F2)
    e = vrf_error(lambda: routes(LAB, vrf="master"))
    assert str(e) == j1("lab-sw1", "master", ["BOGO-A.inet.0"]) + part_c(replay, "lab-sw1", tcmd("master")) + SHARED


# === 39: part c ======================================================================================

def test_39_part_c_from_a_relative_replay_folder(replay: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 39 (90.48 4.5 c): {path} is exactly str(Path(BOGO_REPLAY) / d.name / (slug + ".txt")), as given
    put(replay, "lab-sw1", tcmd("NOPE-X"), F7)
    monkeypatch.chdir(replay.parent)
    monkeypatch.setenv("BOGO_REPLAY", "answers")
    e = vrf_error(lambda: routes(LAB, vrf="NOPE-X"))
    assert str(e) == EXAMPLE_J3 + " Under --replay this answer is the saved file " + str(
        Path("answers") / "lab-sw1" / "show_route_active_path_table_nope_x_inet_0_display_xml.txt") + "."


def test_39_part_c_slug_of_a_name_with_signs(replay: Path) -> None:
    # 39 (90.48 2): the slug of "show route active-path table red.1:x.inet.0 | display xml"
    p = put(replay, "lab-sw1", tcmd("red.1:x"), F6)
    assert p.name == "show_route_active_path_table_red_1_x_inet_0_display_xml.txt"
    e = vrf_error(lambda: routes(LAB, vrf="red.1:x"))
    assert str(e) == (j2("lab-sw1", "red.1:x") + f" Under --replay this answer is the saved file {p}."
                      + m34_none(replay, "lab-sw1", "red.1:x"))  # 2026-12-15 (91.16, 1f-3): J2 sends the IPv6 proof


# === 40: the warning at --save-replay on junos (9.2, DECISION 61) =====================================

def test_40_BOGO_A_then_bogo_a_warns_then_j1(live: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    # 40: one warning, its full text with "may then be refused", after the read, before the VrfError
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {tcmd("BOGO-A"): F2, tcmd("bogo-a"): F5}
    assert strs(routes(LAB, vrf="BOGO-A")) == ROUTES_A
    assert _warnings(capsys.readouterr().err, "BOGO-A") == []
    e = vrf_error(lambda: routes(LAB, vrf="bogo-a"))
    path = save / "lab-sw1" / "show_route_active_path_table_bogo_a_inet_0_display_xml.txt"
    assert _warnings(capsys.readouterr().err) == [warning(path, "bogo-a", "BOGO-A")]
    assert str(e) == EXAMPLE_J1  # live: no part c
    assert path.read_text(encoding="utf-8") == F5  # still written


def test_40_red_1_then_red_1_underscore_warns_then_j3(live: Path, monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    # 40: red-1 (F2 renamed red-1.inet.0) proved; red_1 (F7) shares its file: warning, then J3
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {tcmd("red-1"): F2.replace("BOGO-A.inet.0", "red-1.inet.0"), tcmd("red_1"): F7}
    assert strs(routes(LAB, vrf="red-1")) == ROUTES_A
    e = vrf_error(lambda: routes(LAB, vrf="red_1"))
    path = save / "lab-sw1" / "show_route_active_path_table_red_1_inet_0_display_xml.txt"
    assert _warnings(capsys.readouterr().err, "red-1") == [warning(path, "red_1", "red-1")]
    assert str(e) == j3("lab-sw1", "red_1")


def test_c_40_same_name_twice_gives_no_warning(live: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    # 40 (90.48 4.8): the same name saved again gives no warning
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(live / "saved"))
    FakeConn.answers = {tcmd("BOGO-A"): F2}
    routes(LAB, vrf="BOGO-A")
    routes(LAB, vrf="BOGO-A")
    assert _warnings(capsys.readouterr().err, "BOGO-A") == []


def test_40_no_warning_when_replay_is_set_too(live: Path, monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    # 40 (90.48 4.8): with BOGO_REPLAY set nothing is written, so no warning
    folder, save = live / "replay", live / "saved"
    put(folder, "lab-sw1", tcmd("BOGO-A"), F2)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    monkeypatch.setattr(device, "_Live", no_live)
    assert strs(routes(LAB, vrf="BOGO-A")) == ROUTES_A
    e = vrf_error(lambda: routes(LAB, vrf="bogo-a"))
    assert _warnings(capsys.readouterr().err, "BOGO-A") == []
    assert not save.exists() or list(save.rglob("*.txt")) == []
    assert str(e) == EXAMPLE_J1 + part_c(folder, "lab-sw1", tcmd("bogo-a")) + SHARED


def test_40_the_saved_folder_under_replay(live: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    # 40, 9.3: BOGO-A proved by the file F5 wrote; bogo-a J1 with the shared-file sentence; red-1 J3
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {tcmd("BOGO-A"): F2, tcmd("bogo-a"): F5,
                        tcmd("red-1"): F2.replace("BOGO-A.inet.0", "red-1.inet.0"), tcmd("red_1"): F7}
    routes(LAB, vrf="BOGO-A")
    with pytest.raises(Exception):
        routes(LAB, vrf="bogo-a")
    routes(LAB, vrf="red-1")
    with pytest.raises(Exception):
        routes(LAB, vrf="red_1")
    capsys.readouterr()
    monkeypatch.delenv("BOGO_SAVE_REPLAY")
    monkeypatch.setenv("BOGO_REPLAY", str(save))
    monkeypatch.setattr(device, "_Live", no_live)
    assert strs(routes(LAB, vrf="BOGO-A")) == ROUTES_A
    e = vrf_error(lambda: routes(LAB, vrf="bogo-a"))
    assert str(e) == EXAMPLE_J1 + part_c(save, "lab-sw1", tcmd("bogo-a")) + SHARED
    e = vrf_error(lambda: routes(LAB, vrf="red-1"))
    assert str(e) == j3("lab-sw1", "red-1") + part_c(save, "lab-sw1", tcmd("red-1"))


# === 41 to 44: vrfs(d) on junos ======================================================================

def test_41_vrfs_on_the_lab_answer(replay: Path) -> None:
    # 41 (6.2, DECISION 55): one read, one record row
    put(replay, "lab-sw1", INSTANCE, F9)
    assert vrfs(LAB) == ["BOGO-A", "BOGO-B"]
    assert rows() == [["lab-sw1", INSTANCE, True, ""]]


def _core(name: str, *ribs: str, kind: str = "virtual-router") -> str:
    return ("        <instance-core>\n"
            f"            <instance-name>{name}</instance-name>\n"
            f"            <instance-type>{kind}</instance-type>\n"
            + "".join("            <instance-rib>\n"
                      f"                <irib-name>{r}</irib-name>\n"
                      "                <irib-active-count>1</irib-active-count>\n"
                      "            </instance-rib>\n" for r in ribs)
            + "        </instance-core>\n")


MASTER = _core("master", "inet.0", "inet6.0", kind="forwarding")


def instances(*cores: str) -> str:
    """F11 (an empty <instance-information>) with the cores put in it."""
    head, tail = F11.split("    </instance-information>")
    return head + "".join(cores) + "    </instance-information>" + tail


INSTANCE_CASES: list[tuple[str, str, list[str]]] = [
    ("master-only", instances(MASTER), []),
    ("inet6-only", instances(MASTER, _core("V6", "V6.inet6.0")), ["V6"]),  # changed 2026-12-15 (DESIGN.md 91.16 1f-1)
    ("table-of-another-name", instances(MASTER, _core("Y", "X.inet.0")), []),
    ("listed-twice", instances(MASTER, _core("A", "A.inet.0"), _core("B", "B.inet.0"), _core("A", "A.inet.0")),
     ["A", "B"]),
    ("mgmt_junos-with-table", instances(MASTER, _core("mgmt_junos", "mgmt_junos.inet.0", kind="forwarding")),
     ["mgmt_junos"]),
    ("type-vrf", instances(MASTER, _core("CUST", "CUST.inet6.0", "CUST.inet.0", kind="vrf")), ["CUST"]),
    ("name-the-rule-refuses", instances(MASTER, _core("A B", "A B.inet.0")), ["A B"]),
    ("double-underscore", instances(MASTER, _core("__x__", "__x__.inet.0")), []),
    ("empty-name", instances(MASTER, _core("", ".inet.0")), []),
    ("spaces-at-both-ends", instances(_core("  master  ", "inet.0"), _core("  SP  ", "  SP.inet.0  ")), ["SP"]),
    ("master-last", instances(_core("Z", "Z.inet.0"), MASTER), ["Z"]),
    ("no-rib", instances(MASTER, _core("NORIB")), []),
]


@pytest.mark.parametrize("text, expected", [(t, e) for _, t, e in INSTANCE_CASES],
                         ids=[i for i, _, _ in INSTANCE_CASES])
def test_42_what_vrfs_lists(replay: Path, text: str, expected: list[str]) -> None:
    # 42 (6.2): an instance with an <irib-name> exactly I.inet.0; never master, never "__", never an empty
    # name; each once at its first place; spaces at both ends removed; the name rule does not apply
    put(replay, "lab-sw1", INSTANCE, text)
    assert vrfs(LAB) == expected
    assert commands() == [INSTANCE]


NO_MASTER = ("lab-sw1 did not answer 'show route instance | display xml' with its whole list of routing instances: "
             "the answer holds no instance 'master', which Junos always lists, so it may have been cut short. Read "
             "it again.")


@pytest.mark.parametrize("text", [F10, F11], ids=["F10-no-master", "F11-empty"])
def test_43_no_master_is_an_error(replay: Path, text: str) -> None:
    # 43 (6.4.3, DECISION 57): never [], a ValueError
    put(replay, "lab-sw1", INSTANCE, text)
    e = value_error(lambda: vrfs(LAB))
    assert str(e) == NO_MASTER
    assert commands() == [INSTANCE]


_TAIL = ". On a device with no vrf, call snapshot(d) without vrfs."
_NOT_LISTED = "lab-sw1 did not answer 'show route instance | display xml' with its list of routing instances: "
ODD: list[tuple[str, str, str]] = [
    ("caret-syntax", "                              ^\nsyntax error, expecting <command>.\n",
     re.escape("lab-sw1 refused 'show route instance | display xml': syntax error, expecting <command>. Its vrfs "
               "could not be listed. On a device with no vrf, call snapshot(d) without vrfs.")),
    ("error-permission", "error: permission denied\n",
     re.escape("lab-sw1 refused 'show route instance | display xml': error: permission denied. Its vrfs could not "
               "be listed. On a device with no vrf, call snapshot(d) without vrfs.")),
    ("empty", "", re.escape(_NOT_LISTED + "the answer is not complete XML" + _TAIL)),
    ("plain", "output in plain text\n", re.escape(_NOT_LISTED + "the answer is not complete XML" + _TAIL)),
    ("cut", F9[:len(F9) // 2], re.escape(_NOT_LISTED + "the answer is not complete XML" + _TAIL)),
    ("tag-broken", F9.replace("<instance-core>", "<instance-core", 1),
     re.escape(_NOT_LISTED) + NOT_READABLE + re.escape(_TAIL)),
    ("xnm-error", "<rpc-reply xmlns:junos=\"http://xml.juniper.net/junos/26.2R1.7/junos\">\n"
     "<xnm:error xmlns:xnm=\"http://xml.juniper.net/xnm/1.1/xnm\"><message>this command is not allowed."
     "</message></xnm:error>\n</rpc-reply>\n",
     re.escape(_NOT_LISTED + "it said 'this command is not allowed'" + _TAIL)),
    ("route-information-only", "<rpc-reply xmlns:junos=\"http://xml.juniper.net/junos/26.2R1.7/junos\">\n"
     "    <route-information/>\n</rpc-reply>\n",
     re.escape(_NOT_LISTED + "the answer has no <instance-information>" + _TAIL)),
]


@pytest.mark.parametrize("text, pattern", [(t, p) for _, t, p in ODD], ids=[i for i, _, _ in ODD])
def test_44_refusals_and_odd_answers(replay: Path, capsys: pytest.CaptureFixture[str], text: str,
                                     pattern: str) -> None:
    # 44 (6.4.1, 6.4.2): a ValueError, not a VrfError, not a RuntimeError; never ".'."
    put(replay, "lab-sw1", INSTANCE, text)
    e = value_error(lambda: vrfs(LAB))
    assert re.fullmatch(pattern, str(e)), str(e)
    assert ".'." not in str(e)
    err = capsys.readouterr().err
    if " refused " in pattern:  # 6.4.1: today's warning line is printed by the read
        assert any(w.startswith("warning: lab-sw1 refused 'show route instance | display xml': ")
                   for w in _warnings(err)), err
        assert oks() == [False]
    assert commands() == [INSTANCE]


# === 45: the platform sentences (6.3, DECISION 59) ==================================================

@pytest.mark.parametrize("d, message", [
    (FW1, "vrfs() does not work on platform 'asa' (FW1). Supported platforms: ios, iosxe, nxos, junos."),
    (W1, "vrfs() does not work on platform 'aireos' (W1). Supported platforms: ios, iosxe, nxos, junos."),
    (J1, "vrfs() does not work on platform 'netmiko:juniper_junos' (J1). Supported platforms: ios, iosxe, nxos, "
         "junos. A netmiko: platform gets sessions, show, run and saved outputs only."),
], ids=["asa", "aireos", "netmiko"])
def test_45_vrfs_refused_with_junos_in_the_list(replay: Path, d: Device, message: str) -> None:
    with pytest.raises(ValueError) as e:
        vrfs(d)
    assert str(e.value) == message and type(e.value).__name__ != "VrfError"
    assert device.record() == []


@pytest.mark.parametrize("d, message", [
    (FW1, "snapshot() with vrfs does not work on platform 'asa' (FW1). Supported platforms: ios, iosxe, nxos, junos."),
    (W1, "snapshot() with vrfs does not work on platform 'aireos' (W1). Supported platforms: ios, iosxe, nxos, "
         "junos."),
], ids=["asa", "aireos"])
def test_45_snapshot_with_vrfs_refused_with_junos_in_the_list(replay: Path, d: Device, message: str) -> None:
    with pytest.raises(ValueError) as e:
        snapshot(d, vrfs=["BLUE"])  # type: ignore[call-arg]
    assert str(e.value) == message
    assert device.record() == []


def test_c_45_snapshot_with_vrfs_on_netmiko_refused_before_anything(replay: Path) -> None:
    # contract unclear: case 45 lists snapshot(d, vrfs=["BLUE"]) on netmiko:juniper_junos with "the sentences of
    # 6.3", but 7.1 puts need(interfaces) and need(config) first, and those refuse a netmiko: platform with
    # today's sentence (90.48 6.1; test_18_netmiko_platform_keeps_todays_sentence_first). Taken: 7.1.
    with pytest.raises(ValueError, match=r"platform 'netmiko:juniper_junos' \(J1\)\. Supported platforms: "):
        snapshot(J1, vrfs=["BLUE"])  # type: ignore[call-arg]
    assert device.record() == []


def test_45_vrfs_on_junos_is_read(replay: Path) -> None:
    # 45 (4, 6.1, DECISION 59): need passes on junos, the read is made; platforms.has("junos", "vrfs")
    assert platforms.has("junos", "vrfs")
    put(replay, "lab-sw1", INSTANCE, F9)
    vrfs(LAB)
    assert commands() == [INSTANCE]


# === 46 to 48: snapshot(d, vrfs=[...]) on junos (7, DECISION 58, 62) ===================================

def _lab_tables(replay: Path) -> None:
    put(replay, "lab-sw1", tcmd("BOGO-A"), F2)
    put(replay, "lab-sw1", tcmd("BOGO-B"), F3)


@pytest.mark.parametrize("given", [["BOGO-A", "BOGO-B", "BOGO-A"], ("BOGO-A", "BOGO-B", "BOGO-A")],
                         ids=["list", "tuple"])
def test_46_snapshot_with_instances(replay: Path, tmp_path: Path, given: Any) -> None:
    # 46 (7.4, 7.5, 7.6, 9.4): the reads in order, a name twice read once, version 2, back equal
    _lab_tables(replay)
    s = snapshot(LAB, vrfs=given)  # type: ignore[call-arg]
    assert commands() == [ROUTES, tcmd("BOGO-A"), tcmd("BOGO-B"), LLDP, TERSE, CONFIG]
    assert all(oks())
    assert s.vrfs == ["BOGO-A", "BOGO-B"]
    assert [r["vrf"] for r in s.vrf_routes["BOGO-A"]] == ["BOGO-A", "BOGO-A"]
    assert [r["vrf"] for r in s.vrf_routes["BOGO-B"]] == ["BOGO-B"]
    assert repr(s).endswith(", 2 vrfs)")
    # 7.5: the global table; a snapshot holds IPv4 only until 1f-a (DESIGN.md 91.10 D52), so not the 2 inet6.0 rows
    assert route_list(routes(s)) == golden("junos")["calls"]["routes(d)"]["result"][:-2]
    f = tmp_path / "lab-v2.json"
    s.save(str(f))
    saved = json.loads(f.read_text(encoding="utf-8"))
    # changed 2026-12-14 (DESIGN.md 91.10 1f-8, 12.2 item 13): version 3; this folder has no file for the IPv6 table of
    # BOGO-A (U8), so the IPv6 part is not read, families [4]
    assert saved["version"] == 3 and saved["families"] == [4] and list(saved["vrfs"]) == ["BOGO-A", "BOGO-B"]
    back = load_snapshot(str(f))
    assert back == s and back.vrfs == ["BOGO-A", "BOGO-B"]
    assert strs(routes(s, vrf="BOGO-A")) == ROUTES_A and strs(routes(back, vrf="BOGO-B")) == ROUTES_B
    assert not compare(s, s)


@pytest.mark.parametrize("names, message", [
    (["master"], MASTER_IN_SNAPSHOT),
    (["BOGO-A", "master"], MASTER_IN_SNAPSHOT),
    (("master",), MASTER_IN_SNAPSHOT),
    (["master", "A B"], NAME_RULE.format(name="A B")),
], ids=["master", "second-master", "tuple", "name-rule-first"])
def test_47_master_refused_before_anything(replay: Path, names: Any, message: str) -> None:
    # 47 (7.1, 7.2, DECISION 62): a ValueError (not a VrfError), nothing sent, no record row
    with pytest.raises(ValueError) as e:
        snapshot(LAB, vrfs=names)  # type: ignore[call-arg]
    assert type(e.value) is ValueError, f"{type(e.value).__name__}: {e.value}"
    assert str(e.value) == message
    assert device.record() == []


@pytest.mark.parametrize("name", ["default", "global", "all", "Master"])
def test_47_other_names_are_names_like_any_other(replay: Path, name: str) -> None:
    # 7.2: "default, global and all are names like any other on Junos"
    put(replay, "lab-sw1", tcmd(name), F2.replace("BOGO-A.inet.0", f"{name}.inet.0"))
    s = snapshot(LAB, vrfs=[name])  # type: ignore[call-arg]
    assert s.vrfs == [name] and commands()[1] == tcmd(name)


def test_48_instance_with_no_table_live(live: Path) -> None:
    # 48 (7.4, 5.6 d): J2 then both sentences of part d when live; the record stops after mgmt_junos
    FakeConn.answers = {**lab_answers(), tcmd("BOGO-A"): F2, tcmd("mgmt_junos"): F6, tcmd("BOGO-B"): F3}
    got: list[Any] = []
    e = vrf_error(lambda: got.append(snapshot(LAB, vrfs=["BOGO-A", "mgmt_junos", "BOGO-B"])))  # type: ignore
    assert got == []
    # changed 2026-12-15 (DESIGN.md 91.16, 1f-7, M34): J2 sends the IPv6 proof at its place; this fake session
    # answers it with nothing
    six = "show route active-path table mgmt_junos.inet6.0 | display xml"
    assert str(e) == (j2("lab-sw1", "mgmt_junos") + f" Nor does the answer to '{six}' hold the table "
                      "'mgmt_junos.inet6.0': the answer is not complete XML." + RETURNED + TAKE_BOTH)
    assert (e.device, e.vrf) == ("lab-sw1", "mgmt_junos")  # type: ignore[attr-defined]
    assert commands() == [ROUTES, tcmd("BOGO-A"), tcmd("mgmt_junos"), six]


def test_48_instance_with_no_table_under_replay(replay: Path) -> None:
    # 48: under BOGO_REPLAY, part c then "snapshot() returned nothing." only
    _lab_tables(replay)
    put(replay, "lab-sw1", tcmd("mgmt_junos"), F6)
    e = vrf_error(lambda: snapshot(LAB, vrfs=["BOGO-A", "mgmt_junos", "BOGO-B"]))  # type: ignore[call-arg]
    assert str(e) == (j2("lab-sw1", "mgmt_junos") + part_c(replay, "lab-sw1", tcmd("mgmt_junos"))
                      + m34_none(replay, "lab-sw1", "mgmt_junos") + RETURNED)  # 2026-12-15 (91.16, 1f-3): J2 sends the IPv6 proof
    assert commands() == [ROUTES, tcmd("BOGO-A"), tcmd("mgmt_junos")]


def test_48_other_letters_under_replay(replay: Path) -> None:
    # 48: ["bogo-a"] on F5: J1, c, the shared-file sentence, then "snapshot() returned nothing." only
    put(replay, "lab-sw1", tcmd("bogo-a"), F5)
    e = vrf_error(lambda: snapshot(LAB, vrfs=["bogo-a"]))  # type: ignore[call-arg]
    assert str(e) == EXAMPLE_J1 + part_c(replay, "lab-sw1", tcmd("bogo-a")) + SHARED + RETURNED


def test_48_other_letters_live(live: Path) -> None:
    # 5.6 d: after J1, only "snapshot() returned nothing.", also live
    FakeConn.answers = {**lab_answers(), tcmd("bogo-a"): F5}
    e = vrf_error(lambda: snapshot(LAB, vrfs=["bogo-a"]))  # type: ignore[call-arg]
    assert str(e) == EXAMPLE_J1 + RETURNED


def test_48_route_table_error_live(live: Path) -> None:
    # 5.6 d: after J3 and live, both sentences
    FakeConn.answers = {**lab_answers(), tcmd("NOPE-X"): F7}
    e = vrf_error(lambda: snapshot(LAB, vrfs=["NOPE-X"]))  # type: ignore[call-arg]
    assert str(e) == EXAMPLE_J3 + RETURNED + TAKE_BOTH


def test_48_runtimeerror_inside_a_snapshot_stays_a_runtimeerror(replay: Path) -> None:
    # 5.2.1, 7.4: an answer that is not the XML asked stops the snapshot with today's RuntimeError
    put(replay, "lab-sw1", tcmd("BOGO-A"), "")
    with pytest.raises(RuntimeError) as e:
        snapshot(LAB, vrfs=["BOGO-A", "BOGO-B"])  # type: ignore[call-arg]
    assert type(e.value).__name__ == "RuntimeError"
    assert str(e.value) == f"lab-sw1 did not answer '{tcmd('BOGO-A')}' as asked: the answer is not complete XML."
    assert commands() == [ROUTES, tcmd("BOGO-A")]


# === 49: the conformance case f123 (8.2, DECISION 63) ================================================

def test_49_conformance_case_f123_exists_and_passes() -> None:
    case, saved = REPO / CONFORMANCE_CASE, REPO / CONFORMANCE_SAVED
    assert case.is_file(), f"{CONFORMANCE_CASE} does not exist: step 4c is not built"
    assert saved.is_file(), f"{CONFORMANCE_SAVED} does not exist"
    assert saved.read_bytes() == (VRF / "table_bogo-a_other_case.txt").read_bytes()  # F5, LF line ends
    text = case.read_text(encoding="utf-8")
    head = text.split("edition", 1)[0].splitlines()
    assert "# rule: 12.2" in head and "# with: instance_other_case" in head
    expects = [line for line in head if line.startswith("# expect: ")]
    for words in ("caught VrfError", "a ValueError: True", "vrf: bogo-a"):
        assert f'# expect: prints "{words}"' in expects, (words, expects)
    assert '# expect: not prints "no error"' in expects
    assert 'name="lab-sw1"' in text and "ip=127.0.0.1" in text and 'platform="junos"' in text
    assert re.search(r'routes\(\s*\w+\s*,\s*vrf="bogo-a"\s*\)', text)
    r = subprocess.run([sys.executable, "-m", "pytest", "tests/test_conformance.py", "-q", "-p", "no:cacheprovider",
                        "-k", "f123_routes_instance_other_case"], cwd=REPO, capture_output=True, text=True,
                       timeout=600)
    assert "1 passed" in r.stdout and r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]


# === 50 to 52: odd answers by hand =====================================================================

_NAME_A = "<table-name>BOGO-A.inet.0</table-name>"
_INET0 = ("    <route-table><table-name>inet.0</table-name></route-table>\n"
          "    </route-information>")


@pytest.mark.parametrize("text, beside", [
    (F2.replace(_NAME_A, "<table-name></table-name>"), False),
    (F2.replace(_NAME_A, "<table-name>   </table-name>"), False),
    (F2.replace("            " + _NAME_A + "\n", ""), False),
    (F2.replace(_NAME_A, "<table-name></table-name>").replace("    </route-information>", _INET0), True),
    (F2.replace("            " + _NAME_A + "\n", "").replace("    </route-information>", _INET0), True),
], ids=["empty-name", "spaces-name", "no-name", "empty-name-beside-inet0", "no-name-beside-inet0"])
def test_50_tables_with_an_empty_or_missing_name(replay: Path, text: str, beside: bool) -> None:
    # 50 (5.3): a <route-table> with an empty or missing <table-name> is left out: alone J2; beside inet.0 J1
    assert text != F2
    put(replay, "lab-sw1", tcmd("BOGO-A"), text)
    e = vrf_error(lambda: routes(LAB, vrf="BOGO-A"))
    c = part_c(replay, "lab-sw1", tcmd("BOGO-A"))
    expected = (j1("lab-sw1", "BOGO-A", ["inet.0"]) + c + SHARED if beside
                else j2("lab-sw1", "BOGO-A") + c + m34_none(replay, "lab-sw1", "BOGO-A"))  # 2026-12-15 (91.16, 1f-3): J2 sends the IPv6 proof
    assert str(e) == expected


_ERROR = ("    <route-table-error>\n        <route-table-error-str>No routing tables matching specification."
          "</route-table-error-str>\n    </route-table-error>\n    <cli>")


def test_c_51_table_beside_a_route_table_error_gives_the_table(replay: Path) -> None:
    # 51 (5.2.2): a <route-information> decides, also beside a <route-table-error>: the routes of case 30
    text = F2.replace("    <cli>", _ERROR, 1)
    assert text != F2
    put(replay, "lab-sw1", tcmd("BOGO-A"), text)
    assert strs(routes(LAB, vrf="BOGO-A")) == ROUTES_A


def test_51_empty_route_information_beside_a_route_table_error_is_j2(replay: Path) -> None:
    # 51 (5.2.2): J2, not J3
    text = F6.replace("    <cli>", _ERROR, 1)
    assert text != F6
    put(replay, "lab-sw1", tcmd("BOGO-A"), text)
    e = vrf_error(lambda: routes(LAB, vrf="BOGO-A"))
    assert str(e) == j2("lab-sw1", "BOGO-A") + part_c(replay, "lab-sw1", tcmd("BOGO-A"))


def test_c_52_refusal_mark_then_the_table(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 52 (5.2): the routes of case 30; today's warning line printed; the record row not ok
    put(replay, "lab-sw1", tcmd("BOGO-A"), "error: something went wrong\n" + F2)
    assert strs(routes(LAB, vrf="BOGO-A")) == ROUTES_A
    assert any(w.startswith(f"warning: lab-sw1 refused '{tcmd('BOGO-A')}': error: something went wrong")
               for w in _warnings(capsys.readouterr().err))
    assert oks() == [False]


# === 53: a refused command on iosxe and nxos (15.1, DECISION 67) ======================================

CARET = {"iosxe": "     ^\n% Invalid input detected at '^' marker.\n", "nxos": "     ^\n% Invalid command at '^' marker.\n"}
WORDS = {"iosxe": "% Invalid input detected at '^' marker", "nxos": "% Invalid command at '^' marker"}
BY = {"iosxe": R1, "nxos": N1}


def refused(d: Device, name: str) -> str:
    return (f"{d.name} refused 'show ip route vrf {name}': {WORDS[d.platform]}. The table of the vrf '{name}' could "
            f"not be read.")


def test_c_15_1_the_example_of_the_contract() -> None:
    # 15.1: "N1 refused 'show ip route vrf BLUE': % Invalid command at '^' marker. The table of the vrf 'BLUE'
    # could not be read." (a check of this file)
    assert refused(N1, "BLUE") == ("N1 refused 'show ip route vrf BLUE': % Invalid command at '^' marker. The table "
                                   "of the vrf 'BLUE' could not be read.")


R53 = [("iosxe", "GREEN"), ("iosxe", "default"), ("iosxe", "all"), ("iosxe", "global"), ("nxos", "GREEN"),
       ("nxos", "default")]


@pytest.mark.parametrize("platform, name", R53, ids=[f"{p}-{n}" for p, n in R53])
def test_53_refused_command_under_replay(replay: Path, capsys: pytest.CaptureFixture[str], platform: str,
                                         name: str) -> None:
    # 53: the warning line, then part a0; no part b; part c without the shared-file sentence; row not ok
    d, command = BY[platform], f"show ip route vrf {name}"
    put(replay, d.name, command, CARET[platform])
    e = vrf_error(lambda: routes(d, vrf=name))
    assert str(e) == refused(d, name) + part_c(replay, d.name, command)
    assert (e.device, e.vrf) == (d.name, name)  # type: ignore[attr-defined]
    assert any(w.startswith(f"warning: {d.name} refused '{command}'") for w in _warnings(capsys.readouterr().err))
    assert [r[:3] for r in rows()] == [[d.name, command, False]]


def _golden_live_answers(d: Device) -> dict[str, str]:
    platform = d.platform
    return {c: (GOLDEN / "answers" / d.name / f"{slug(c)}.txt").read_text(encoding="utf-8")
            for _, c, _, _ in golden(platform)["snapshot"]["record"]}


@pytest.mark.parametrize("platform, name", R53, ids=[f"{p}-{n}" for p, n in R53])
def test_53_refused_command_live(live: Path, capsys: pytest.CaptureFixture[str], platform: str, name: str) -> None:
    d, command = BY[platform], f"show ip route vrf {name}"
    FakeConn.answers = {command: CARET[platform]}
    e = vrf_error(lambda: routes(d, vrf=name))
    assert str(e) == refused(d, name)
    assert any(w.startswith(f"warning: {d.name} refused '{command}'") for w in _warnings(capsys.readouterr().err))
    assert oks() == [False]


S53 = [("iosxe", "GREEN"), ("iosxe", "default"), ("iosxe", "all"), ("nxos", "GREEN")]


@pytest.mark.parametrize("platform, name", S53, ids=[f"{p}-{n}" for p, n in S53])
def test_53_refused_command_inside_a_snapshot_under_replay(replay: Path, platform: str, name: str) -> None:
    # 53: part d gives only "snapshot() returned nothing."
    d, command = BY[platform], f"show ip route vrf {name}"
    put(replay, d.name, command, CARET[platform])
    e = vrf_error(lambda: snapshot(d, vrfs=[name]))  # type: ignore[call-arg]
    assert str(e) == refused(d, name) + part_c(replay, d.name, command) + RETURNED


@pytest.mark.parametrize("platform, name", S53, ids=[f"{p}-{n}" for p, n in S53])
def test_53_refused_command_inside_a_snapshot_live(live: Path, platform: str, name: str) -> None:
    # 53: "part d snapshot() returned nothing. only, also live"
    d, command = BY[platform], f"show ip route vrf {name}"
    FakeConn.answers = {**_golden_live_answers(d), command: CARET[platform]}
    e = vrf_error(lambda: snapshot(d, vrfs=[name]))  # type: ignore[call-arg]
    assert str(e) == refused(d, name) + RETURNED


# === 54: _first loses its trailing full stops (15.2, DECISION 68) ======================================

def said(d: Device, name: str, first: str) -> str:
    return (f"{d.name} has no vrf '{name}', or did not answer 'show ip route vrf {name}' with its table: the answer "
            f"holds no line 'Routing Table: {name}'. It said: '{first}'. vrfs(d) lists the vrfs of a device that "
            f"have an IPv4 or an IPv6 table; a vrf name is case-sensitive.")  # changed 2026-12-15 (91.16, M38): R1 only


FIRST_NEW = [
    ("one-stop", "Some text here.\n", "Some text here"),
    ("two-stops", "Some text here..\n", "Some text here"),
    ("121-chars-stripped-then-not-cut", "% " + "y" * 118 + ".\n", "% " + "y" * 118),
    ("stops-then-spaces", "Some text here.   \n", "Some text here"),
]
FIRST_KEPT = [
    ("stops-only", "....\n", "...."),
    ("long-with-stop", "% " + "y" * 150 + ".\n", "% " + "y" * 118 + "..."),
    ("pinned-LONG-of-4a", "% " + "y" * 150 + "\n", "% " + "y" * 118 + "..."),
]


@pytest.mark.parametrize("text, first", [(t, f) for _, t, f in FIRST_NEW], ids=[i for i, _, _ in FIRST_NEW])
def test_54_first_without_its_trailing_stops(replay: Path, text: str, first: str) -> None:
    # 54 (15.2): every trailing full stop removed BEFORE the cut at 120 characters; no ".'."
    put(replay, "R1", "show ip route vrf DOT", text)
    e = vrf_error(lambda: routes(R1, vrf="DOT"))
    assert str(e) == said(R1, "DOT", first) + part_c(replay, "R1", "show ip route vrf DOT")
    assert ".'." not in str(e)


@pytest.mark.parametrize("text, first", [(t, f) for _, t, f in FIRST_KEPT], ids=[i for i, _, _ in FIRST_KEPT])
def test_c_54_first_kept_as_today(replay: Path, text: str, first: str) -> None:
    # 54 (15.2): a line of full stops only is kept as it is; the "..." of a cut line is Bogolang's and stays
    put(replay, "R1", "show ip route vrf DOT", text)
    e = vrf_error(lambda: routes(R1, vrf="DOT"))
    assert str(e) == said(R1, "DOT", first) + part_c(replay, "R1", "show ip route vrf DOT")


NXOS_HEADER = "VRF-Name                           VRF-ID State   Reason\n"
VRFS_FIRST = [
    ("iosxe-no-header", R1, "Some other text.\n",
     "R1 did not answer 'show vrf' with its list of vrfs: the answer has no header line Name, Default RD, Protocols, "
     "Interfaces. It said: 'Some other text'. On a device with no vrf, call snapshot(d) without vrfs."),
    ("nxos-no-header", N1, "Some other text..\n",
     "N1 did not answer 'show vrf' with its list of vrfs: the answer has no header line VRF-Name, VRF-ID, State, "
     "Reason. It said: 'Some other text'. On a device with no vrf, call snapshot(d) without vrfs."),
    ("nxos-no-row-default", N1, "Some note.\n" + NXOS_HEADER + f"{'BLUE':<35}{'3':>6} {'Up':<7} --\n",
     "N1 did not answer 'show vrf' with its whole list of vrfs: the answer holds no row for the vrf 'default', "
     "which nxos always lists, so it may have been cut short. It said: 'Some note'. Read it again."),
]


@pytest.mark.parametrize("d, text, message", [(d, t, m) for _, d, t, m in VRFS_FIRST], ids=[i for i, *_ in VRFS_FIRST])
def test_54_vrfs_sentences_that_quote_first(replay: Path, d: Device, text: str, message: str) -> None:
    # 54 (15.2): "One change serves the three It said: '{first}'. sentences"
    put(replay, d.name, "show vrf", text)
    e = value_error(lambda: vrfs(d))
    assert str(e) == message
