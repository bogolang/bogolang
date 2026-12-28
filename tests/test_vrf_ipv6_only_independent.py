"""Independent tests of step 1f-b of 0.4.0: a VRF that has IPv6 only, on ios, iosxe and junos (contract
draft-1fb-v3 of 2026-12-14, kept outside the repository, to become a part of DESIGN.md 91.10 section 18 or a section
after it: rules 1f-1, 1f-2, 1f-3, 1f-7, 1f-15 to 1f-18; messages M34, M38; decisions D37, D70 to D75, D78; cases
X156 to X162, X170, X194 to X210; planted faults PF70, PF113 to PF127; rulings R-FB1 to R-FB15). Its sections 5.1
(P7a) and 5.2 (V19a) were built in steps 1c and 1d-b and have their own tests: they are not tested again here.

Written from the contract only, by a worker who never read the code of step 1f-b. The builder may not edit this file:
a disagreement goes to the orchestrator with both readings. Where the contract can be read two ways, or collides with
the tree of 33b9673, the place is marked READINGn and listed in the notes of the test writer (outside the repository).

Three kinds of test:
- STAYS (test_stays_*): what 33b9673 does and 1f-b must keep, compared with tests/step1fb_golden/today.json (captured
  once at 33b9673 by tests/step1fb_golden/capture.py, never made again). They pass today.
- MOVES (test_moves_*, and the case tests that say "golden"): what the contract moves on purpose. Each pins both
  sides: the golden's old outcome, then the new one, written by hand from the contract.
- NEW (every other test): the behaviour of 1f-b. They fail today, because the feature is missing.
- LAB (names end in _lab): they read the masked lab answers that the builder copies into tests/ipv6_lab/vrf6
  (contract section 4). Until those files land they fail with the words "LAB FILE NOT YET COPIED".

Planted faults and the tests that catch them:
- PF70: test_X159_*, test_X200_*, test_stays_golden[junos routes V6ONLY J1].
- PF127: test_X158_*, test_X162_*, test_X194_*. (2026-12-15, merge of 1f-b: builder point 2 as ruled: the contract's
  PF112 for this fault is named PF127 in DESIGN.md 91.16, since PF112 was already taken; label changed here.)
- PF113: test_X200_*, test_stays_golden[junos routes V6ONLY J1], test_stays_golden[junos routes bogo-a other case].
- PF114: test_X199_*.
- PF115: test_X195_*.
- PF116: test_X156_*, test_X160_*, test_1f_1_*.
- PF117: test_X170_*, test_X203_*.
- PF118: test_X202_*.
- PF119: test_X205_*.
- PF120: test_X196_*, test_X201_*.
- PF121: test_X158_*, test_X200_*, test_X206_*, test_moves_hint_only_M38, test_stays_golden[nxos *].
- PF122: test_X207_*.
- PF123: test_X204_*, test_X208_*.
- PF124: test_X209_*, test_X210_*, test_moves_hint_only_M38[* default|global|all|master].
- PF125: test_X197_*.
- PF126: test_X198_*.

Nothing is contacted: saved answers under BOGO_REPLAY, a session object that answers from a table, or netmiko's
ConnectHandler replaced by a class that answers from a table. The live transport otherwise fails at once.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import keyring
import netmiko
import pytest

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "step1fb_golden"
VRF6 = TESTS / "ipv6_lab" / "vrf6"
sys.path.insert(0, str(GOLDEN))

import f_answers as A  # noqa: E402
from bogolang import device  # noqa: E402
from bogolang import routes as routes_module  # noqa: E402
from bogolang.device import Device  # noqa: E402
from bogolang.net import IP  # noqa: E402
from bogolang.routes import routes, vrfs  # noqa: E402
from bogolang.snapshot import VrfError, load_snapshot, snapshot  # noqa: E402

TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))
G: dict[str, Any] = TODAY["sets"]
if TODAY["commit"] != "33b9673" or len(G) < 80 or set(G) != set(A.SETS):
    raise AssertionError("tests/step1fb_golden/today.json does not match f_answers.SETS: the golden is damaged")

# --- the words of the contract (2.6), written out whole -------------------------------------------------------------

IOS_OLD = "vrfs(d) lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive."
IOS_M38 = "vrfs(d) lists the vrfs of a device that have an IPv4 or an IPv6 table; a vrf name is case-sensitive."
J2_OLD = "vrfs(d) lists the routing instances that have one."
J3_OLD = "vrfs(d) lists the routing instances that have an IPv4 table."
J_M38 = "vrfs(d) lists the routing instances that have an IPv4 or an IPv6 table."
GLOBAL = " The global table is read with routes(d), with no vrf."
ALL = " vrfs(d) lists the vrfs; read each with its own name."
SNAP = " snapshot() returned nothing."
ADVICE = (" A name typed wrong, or a vrf removed since the list was made, is not read: take both pictures with "
          "vrfs=vrfs(d).")
SHARED = (" Two vrf names share one saved file when they differ only by case or by signs other than a to z and 0 to 9.")
JNOT = "No routing tables matching specification"
v4, v6, jt = A.v4, A.v6, A.jt
V4G, V6G = A.IOS["V4"], A.IOS["V6"]


def p(folder: Path | None, d: str, command: str) -> str:
    """{path}: the replay folder joined with the device name and the slug of the command, with the path signs of the
    system (2.6)."""
    return str(Path(folder or ".") / d / A.slug(command))


def tail4(folder: Path | None, d: str, command: str) -> str:
    return f" Under --replay this answer is the saved file {p(folder, d, command)}." if folder else ""


def ios_line(d: str, vrf: str, said: str, folder: Path | None, extra: str = "") -> str:
    """The "no line" sentence of 90.48 4.5 b with M38, today's extra hint, then the replay tail of the IPv4 file."""
    return (f"{d} has no vrf '{vrf}', or did not answer '{v4(vrf)}' with its table: the answer holds no line "
            f"'Routing Table: {vrf}'. It said: '{said}'. {IOS_M38}{extra}" + tail4(folder, d, v4(vrf)))


def m34_ios(d: str, vrf: str, why6: str, folder: Path | None, exists: bool = True) -> str:
    t = f"; under --replay it is the saved file {p(folder, d, v6(vrf))}" if folder and exists else ""
    return f" Nor does the answer to '{v6(vrf)}' prove an IPv6 table of the vrf '{vrf}': {why6}{t}."


def j2_line(d: str, vrf: str, folder: Path | None, extra: str = "") -> str:
    c = jt(f"{vrf}.inet.0")
    return (f"{d} answered '{c}' with no table '{vrf}.inet.0' and no error: the routing instance '{vrf}' may exist "
            f"with no IPv4 table, or with one that holds no route now. {J_M38}{extra}" + tail4(folder, d, c))


def j3_line(d: str, vrf: str, said: str, folder: Path | None, extra: str = "") -> str:
    c = jt(f"{vrf}.inet.0")
    return (f"{d} has no routing instance '{vrf}' with an IPv4 table, or did not answer '{c}' with its table: the "
            f"answer is an error, not a table. It said: '{said}'. {J_M38}{extra}" + tail4(folder, d, c))


def m34_j(d: str, vrf: str, why6: str, folder: Path | None, exists: bool = True) -> str:
    c = jt(f"{vrf}.inet6.0")
    t = f"; under --replay it is the saved file {p(folder, d, c)}" if folder and exists else ""
    return f" Nor does the answer to '{c}' hold the table '{vrf}.inet6.0': {why6}{t}."


def no_saved(folder: Path, d: str, command: str) -> str:
    return f"there is no saved answer for it under --replay (the file needed is {p(folder, d, command)})"


def m33(d: str, vrf: str, why: str) -> str:
    return (f"warning: {d}: the IPv6 routing table of the vrf '{vrf}' was not read: {why}. The IPv4 table is given; an "
            "IPv6 lookup on it is an error.")


def m35(d: str, why: str) -> str:
    return f"warning: {d}: snapshot(): the IPv6 part was not read: {why}. The snapshot holds the IPv4 part only."


def m9(d: str, command: str, n: int, line: str) -> str:
    return (f"warning: {d} printed a log message inside its answer to '{command}', line {n}; it is not part of the "
            f"table: '{line}'")


def u8(folder: Path, d: str, command: str) -> str:
    return (f"there is no saved answer for '{command}' under --replay (the file needed is {p(folder, d, command)}; "
            "save the answers again with --save-replay to see the IPv6 routes)")


def u1(folder: Path | None, d: str, command: str, n: int, line: str) -> str:
    t = f"; under --replay this answer is the saved file {p(folder, d, command)}" if folder else ""
    return (f"line {n} of the answer to '{command}' is a line Bogolang does not read in an IPv6 routing table: "
            f"'{line}'{t}")


def replay_missing(folder: Path, d: str, command: str) -> str:
    """2.8 form (a): the replay RuntimeError of device._Replay.send"""
    return f"Replay mode has no saved output for '{command}'. The file needed is {p(folder, d, command)}."


# --- the run ---------------------------------------------------------------------------------------------------------

def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    r = tmp_path / "answers"
    r.mkdir()
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY", "NTC_TEMPLATES_DIR", "BOGO_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-15T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return r


def place(root: Path, name: str, monkeypatch: pytest.MonkeyPatch,
          change: dict[str, str | None] | None = None) -> Path:
    """Write the answer set into root/<n>/<device>/, with changes (command -> text, or None to remove), point
    BOGO_REPLAY at root/<n> and give that replay folder."""
    folder = root / f"set{len(list(root.iterdir()))}"
    dev = A.write_set(folder, name)
    for c, text in (change or {}).items():
        if text is None:
            (dev / A.slug(c)).unlink()
        else:
            with open(dev / A.slug(c), "w", encoding="utf-8", newline="") as f:
                f.write(text)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return folder


def put(root: Path, d: str, files: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Path:
    """A replay folder holding exactly these answers of device d."""
    folder = root / f"set{len(list(root.iterdir()))}"
    (folder / d).mkdir(parents=True)
    for c, text in files.items():
        with open(folder / d / A.slug(c), "w", encoding="utf-8", newline="") as f:
            f.write(text)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    return folder


def dev(name: str) -> Device:
    s = A.SETS[name]
    return Device(name=s["device"], ip=IP(A.IPS[s["device"]]), platform=s["platform"])


def mk(d: str, platform: str) -> Device:
    return Device(name=d, ip=IP({"R1": "192.0.2.1", "SW1": "192.0.2.14"}.get(d) or A.IPS[d]), platform=platform)


def commands() -> list[str]:
    return [e.command for e in device.record()]


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def warnings_of(err: str) -> list[str]:
    return [x for x in err.splitlines() if x.startswith("warning:")]


def rows(table: list[Any]) -> list[list[list[str]]]:
    return [[[c, r[c]] for c in r.columns] for r in table]


def route(r: Any) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def shape(x: Any) -> Any:
    """As tests/step1fb_golden/capture.py shapes a result."""
    if isinstance(x, list):
        return [shape(t) for t in x] if x and not isinstance(x[0], str) else x
    if hasattr(x, "lookup"):
        return {"routes": [route(r) for r in x], "families": list(x.families) if x.families else x.families,
                "ipv6_unread": x.ipv6_unread}
    return {"routes": rows(x.routes), "vrf_routes": {k: rows(v) for k, v in x.vrf_routes.items()},
            "neighbors": rows(x.neighbors), "interfaces": rows(x.interfaces), "config_lines": len(x.config.lines),
            "families": list(x.families) if x.families else x.families, "ipv6_unread": x.ipv6_unread}


def call(d: Device, c: list[Any]) -> Any:
    if c[0] == "routes":
        return routes(d, vrf=c[1]) if c[1] else routes(d)
    if c[0] == "vrfs":
        return vrfs(d)
    if c[0] == "snapshot":
        return snapshot(d, vrfs=list(c[1]))
    if c[0] == "snapshot_vrfs":
        return snapshot(d, vrfs=vrfs(d))
    if c[0] == "loop":
        return [routes(d, vrf=n) for n in vrfs(d)]
    raise AssertionError(c)


def outcome(name: str) -> dict[str, Any]:
    """The outcome of a set, in the shape of the golden (paths as written, not masked)."""
    err = io.StringIO()
    start = len(device.record())
    with contextlib.redirect_stderr(err):
        try:
            one: dict[str, Any] = {"result": shape(call(dev(name), A.SETS[name]["call"]))}
        except Exception as e:  # noqa: BLE001
            one = {"raises": [type(e).__name__, str(e)]}
    one["record"] = [[e.device, e.command, e.ok, None if e.error is None else str(e.error)]
                     for e in device.record()[start:]]
    one["stderr"] = err.getvalue()
    return json.loads(json.dumps(one))


def gold(name: str, folder: Path) -> dict[str, Any]:
    """The golden of a set, <ANSWERS> made the folder of this run with the path signs of this system."""
    def unmask(v: Any) -> Any:
        if isinstance(v, str):
            return re.sub(r"<ANSWERS>([^ '\"]*)", lambda m: str(folder) + m[1].replace("\\", os.sep), v)
        if isinstance(v, list):
            return [unmask(x) for x in v]
        if isinstance(v, dict):
            return {k: unmask(x) for k, x in v.items()}
        return v
    return unmask(G[name])


def raises(fn: Callable[[], Any]) -> BaseException:
    with pytest.raises(BaseException) as e:
        fn()
    return e.value


def vrf_error(fn: Callable[[], Any]) -> str:
    e = raises(fn)
    assert type(e) is VrfError, f"{type(e).__name__}: {e}"
    return str(e)


# --- the lab files of contract section 4 (copied masked by the builder) ----------------------------------------------

LAB_NEED = {
    "": ["R1/show_vrf.txt", "R1/show_ip_route_vrf_v6only.txt", "R1/show_ipv6_route_vrf_v6only.txt",
         "R1/show_ip_route_vrf_noaf.txt", "R1/show_ipv6_route_vrf_noaf.txt", "R1/show_ip_route_vrf_nosuch.txt",
         "R1/show_ipv6_route_vrf_nosuch.txt", "SW1/show_route_instance_display_xml.txt",
         "SW1/show_route_active_path_table_v6only_inet_0_display_xml.txt",
         "SW1/show_route_active_path_table_v6only_inet6_0_display_xml.txt",
         "SW1/show_route_active_path_table_nosuch_inet_0_display_xml.txt",
         "SW1/show_route_active_path_table_nosuch_inet6_0_display_xml.txt"],
    "R1-lower": ["R1/show_ip_route_vrf_v6only.txt", "R1/show_ipv6_route_vrf_v6only.txt"],
    "SW1-lower": ["SW1/show_route_active_path_table_v6only_inet_0_display_xml.txt",
                  "SW1/show_route_active_path_table_v6only_inet6_0_display_xml.txt"],
}


def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sub: str = "") -> Path:
    """A copy of tests/ipv6_lab/vrf6 (or of its folder sub) in tmp_path, BOGO_REPLAY pointed at it. The copy is of
    the bytes, so the line ends are those of the files (CR LF, contract F-B41, `tests/ipv6_lab/** -text`)."""
    src = VRF6 / sub if sub else VRF6
    missing = [x for x in LAB_NEED[sub] if not (src / x).is_file()]
    if missing:
        pytest.fail(f"LAB FILE NOT YET COPIED (lands with 1f-b, contract section 4): {src}: {', '.join(missing)}")
    dst = tmp_path / ("lab-" + (sub or "vrf6"))
    shutil.copytree(src, dst)
    monkeypatch.setenv("BOGO_REPLAY", str(dst))
    return dst


R1 = mk("R1", "iosxe")
SW1 = mk("SW1", "junos")
R9 = mk("R9", "iosxe")
SW9 = mk("SW9", "junos")
IOS_PLATFORMS = [("iosxe", "R9"), ("ios", "R8")]

# ==================================================================================================
# STAYS: every set the contract does not move gives exactly what 33b9673 gave (3.1, 2.7, D75)
# ==================================================================================================

# sets whose outcome the contract moves, each pinned by its own test below
HINT_ONLY = [f"{p_} routes {x}" for p_ in ("iosxe", "ios") for x in (
    "NOSUCH other words", "V6ONLY sentence of OTHER", "V6ONLY sentence and a line", "default", "global", "all")] + [
    f"{p_} snapshot default" for p_ in ("iosxe", "ios")] + [
    "junos routes NOSUCH", "junos routes default", "junos routes global", "junos routes master"]
NEW = [f"{p_} {x}" for p_ in ("iosxe", "ios") for x in (
    "vrfs", "routes V6ONLY", "routes V6ONLY no v6 file", "routes NOSUCH", "snapshot BLUE V6ONLY",
    "snapshot NOSUCH BLUE", "old folder snapshot", "old folder loop", "old folder b snapshot", "old folder b loop")] + [
    f"junos {x}" for x in (
        "vrfs", "routes V6ONLY", "routes V6ONLY no v6 file", "snapshot V6ONLY BOGO-A", "snapshot NOSUCH6",
        "snapshot v6only", "old folder snapshot", "old folder loop", "old folder b snapshot")]
STAYS = [n for n in A.SETS if n not in HINT_ONLY and n not in NEW]
if set(HINT_ONLY) - set(A.SETS) or set(NEW) - set(A.SETS) or len(STAYS) < 30:
    raise AssertionError("the lists of moved sets do not match f_answers.SETS")


@pytest.mark.parametrize("name", STAYS)
def test_stays_golden(root: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    # 3.1: every IPv4 row; a VRF proved by IPv4 (1b-6, 1c-4); refusals and a' word for word; J1's words; NX-OS, ASA
    # (2.7, G12, D75: no IPv6 command, the old hint kept); vrfs(d) of a device with no IPv6-only VRF
    folder = place(root, name, monkeypatch)
    assert outcome(name) == gold(name, folder)


@pytest.mark.parametrize("name", HINT_ONLY)
def test_moves_hint_only_M38(root: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    # M38 (2.6, R-FB5, D75): the old hint replaced in every VrfError of ios, iosxe, junos that carried it; nothing
    # else moves: the same record (no IPv6 command: 1f-15, D71, D78), the same standard error. Golden first.
    folder = place(root, name, monkeypatch)
    g = gold(name, folder)
    assert g["raises"][0] == "VrfError"
    old = [h for h in (IOS_OLD, J2_OLD, J3_OLD) if h in g["raises"][1]]
    assert len(old) == 1 and g["raises"][1].count(old[0]) == 1
    new = IOS_M38 if old[0] == IOS_OLD else J_M38
    got = outcome(name)
    assert got["raises"] == ["VrfError", g["raises"][1].replace(old[0], new)]
    assert got["record"] == g["record"] and len(got["record"]) == (2 if "snapshot" in name else 1)
    assert got["stderr"] == g["stderr"]
    assert "Nor does" not in got["raises"][1]


# ==================================================================================================
# vrfs(d) (1f-1, D73): X156, X160
# ==================================================================================================

@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X156_vrfs_lists_ipv6_alone_not_an_empty_row(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
                                                      d: str) -> None:
    # X156, 1f-1, F-B24 [PF116]: golden ['BLUE', 'MGMT'] (V6ONLY and NOAF left out); now V6ONLY listed in answer
    # order, NOAF (empty Protocols) still left out; one command, nothing on standard error
    name = f"{platform} vrfs"
    assert G[name]["result"] == ["BLUE", "MGMT"]
    place(root, name, monkeypatch)
    got = outcome(name)
    assert got["result"] == ["BLUE", "MGMT", "V6ONLY"]
    assert [r[1] for r in got["record"]] == ["show vrf"] and got["stderr"] == ""


def test_X156_vrfs_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    lab(tmp_path, monkeypatch)
    assert vrfs(R1) == ["BLUE", "MGMT", "V6ONLY"]
    assert commands() == ["show vrf"]


def test_1f_1_ios_protocols_split_on_comma(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1f-1: "the rows whose protocols, split on ',', hold ipv4 or ipv6"; a row with neither is not listed (D73);
    # a name that starts with __ is never listed (90.48, kept)
    text = A.crlf("  Name                             Default RD                  Protocols   Interfaces\n"
                  "  A6                               <not set>                   ipv6,ipv4   Lo1\n"
                  "  NONE                             <not set>                   ipv6x       Lo2\n"
                  "  __own__                          <not set>                   ipv6        Lo3\n"
                  "  B6                               <not set>                   ipv6        Lo4\n")
    put(root, "R9", {"show vrf": text}, monkeypatch)
    assert vrfs(R9) == ["A6", "B6"]


def test_X160_vrfs_junos_lists_inet6_alone(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X160, 1f-1, F-B31 [PF116]: golden the first three; now V6ONLY too; no __ name, no master, none of the three
    # instances with no instance-rib (__juniper_private4__, __master.anon__, mgmt_junos)
    assert G["junos vrfs"]["result"] == ["BOGO-A", "BOGO-B", "BOTH46"]
    place(root, "junos vrfs", monkeypatch)
    got = outcome("junos vrfs")
    assert got["result"] == ["BOGO-A", "BOGO-B", "BOTH46", "V6ONLY"]
    assert len(got["record"]) == 1 and got["stderr"] == ""


def test_X160_vrfs_junos_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    lab(tmp_path, monkeypatch)
    assert vrfs(SW1) == ["BOGO-A", "BOGO-B", "BOTH46", "V6ONLY"]


def test_1f_1_junos_each_once_and_only_inet_tables(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1f-1: an irib NAME.inet.0 or NAME.inet6.0 of the instance itself, each name once, in answer order; another
    # table of the instance (NAME.inet.1, NAME.mpls.0) or a table of another name does not list it (D73)
    text = A.instances(("master", ["inet.0", "inet6.0"]), ("S6", ["S6.inet6.0", "S6.inet6.0"]),
                       ("MP", ["MP.mpls.0", "MP.inet.1"]), ("XO", ["OTHER.inet6.0"]), ("__p__", ["__p__.inet6.0"]),
                       ("D", ["D.inet6.0", "D.inet.0"]))
    put(root, "SW9", {A.J["VRFS"]: text}, monkeypatch)
    assert vrfs(SW9) == ["S6", "D"]


def test_1f_1_vrfs_docstring() -> None:
    # 1f-1, 2.6 (R-FB5): the docstring and its body
    doc = " ".join((vrfs.__doc__ or "").split())
    assert doc.startswith("The names of the VRFs of a device that have an IPv4 or an IPv6 table.")
    assert "On ios and iosxe, the VRFs whose protocols hold ipv4 or ipv6" in doc
    assert "On junos, the routing instances that have a table NAME.inet.0 or NAME.inet6.0, never master" in doc


def test_1f_1_reference_page_made_again() -> None:
    # 1f-1: docs/reference.md made again from the docstring (READING10: pages land with 1f-b, not with 1i)
    page = " ".join((TESTS.parent / "docs" / "reference.md").read_text(encoding="utf-8").split())
    assert "The names of the VRFs of a device that have an IPv4 or an IPv6 table." in page
    assert "The names of the VRFs of a device that have an IPv4 table." not in page


def test_3_3_planning_page_sentence_replaced() -> None:
    # READING10. 3.3: docs/planning-routes-acl.md line 177 ("An IPv6-only VRF is still a `VrfError` in this
    # version") replaced
    page = (TESTS.parent / "docs" / "planning-routes-acl.md").read_text(encoding="utf-8")
    assert "An IPv6-only VRF is still a `VrfError`" not in page


# ==================================================================================================
# routes(d, vrf=X) on ios and iosxe (1f-2, 1f-16 to 1f-18)
# ==================================================================================================

def check_v6only_table(t: Any, err: str, nets: list[str]) -> None:
    """2.5: X proved and read whole: the IPv6 rows only, in answer order, (4, 6), "", nothing on standard error,
    t.ipv4 an empty table whose IPv4 lookup is None, len(t) the number of IPv6 rows."""
    assert [str(r.net) for r in t] == nets and all(r.net.version == 6 for r in t)
    assert t.families == (4, 6) and type(t.families) is tuple and t.ipv6_unread == ""
    assert err == ""
    assert len(t) == len(nets) and len(t.ipv4) == 0 and t.ipv4.lookup(IP("192.0.2.1")) is None
    assert t.lookup(IP("192.0.2.1")) is None


IOS_NETS = ["2001:db8:61::/64", "2001:db8:61::1/128", "2001:db8:6100::/48", "ff00::/8"]


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X157_ipv6_only_vrf_is_a_table(root: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str], platform: str, d: str) -> None:
    # X157, 1f-2, 1f-16, 1f-17, D37, 2.2 table row 2: golden a VrfError and one record row; now two record rows and
    # a table of four IPv6 rows (C, L, S to Null0, L FF00::/8)
    name = f"{platform} routes V6ONLY"
    assert G[name]["raises"][0] == "VrfError" and len(G[name]["record"]) == 1
    place(root, name, monkeypatch)
    t = routes(dev(name), vrf="V6ONLY")
    check_v6only_table(t, capsys.readouterr().err, IOS_NETS)
    assert [r.protocol for r in t] == ["C", "L", "S", "L"]
    assert t.lookup(IP("2001:db8:61::5")) is t.routes[0]
    assert [str(r) for r in t][2] == "S 2001:db8:6100::/48 discards the traffic, Null0"
    assert [str(r) for r in t][3] == "L ff00::/8 receives the traffic itself, Null0"
    assert commands() == [v4("V6ONLY"), v6("V6ONLY")]
    assert all(e.ok for e in device.record())


def test_X157_ipv6_only_vrf_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path,
                                capsys: pytest.CaptureFixture[str]) -> None:
    lab(tmp_path, monkeypatch)
    t = routes(R1, vrf="V6ONLY")
    check_v6only_table(t, capsys.readouterr().err, IOS_NETS)
    assert [r.protocol for r in t] == ["C", "L", "S", "L"]
    assert t.lookup(IP("2001:db8:61::5")) is t.routes[0]
    assert commands() == [v4("V6ONLY"), v6("V6ONLY")]


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X158_unknown_vrf_two_commands_M38_M34(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
                                                d: str) -> None:
    # X158, X31 changed (R-FB4), 1f-18, D74 [PF127, PF121]: golden one record row and the old hint; now two record
    # rows, M38, the IPv4 replay tail, then M34 with its replay tail inside, before its end full stop
    name = f"{platform} routes NOSUCH"
    g = G[name]
    assert len(g["record"]) == 1 and IOS_OLD in g["raises"][1]
    folder = place(root, name, monkeypatch)
    got = outcome(name)
    want = (ios_line(d, "NOSUCH", "% IP routing table vrf NOSUCH does not exist", folder)
            + m34_ios(d, "NOSUCH", "it said '% IPv6 routing table NOSUCH does not exist'", folder))
    assert got["raises"] == ["VrfError", want]
    assert [r[1] for r in got["record"]] == [v4("NOSUCH"), v6("NOSUCH")]
    assert got["stderr"] == ""
    # the start of today's sentence is kept (D74): a program reading it still reads it
    assert want.startswith(g["raises"][1].replace("<ANSWERS>", "")[:150])


def test_X158_no_family_and_unknown_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    # X158 (lab forms I/12 to I/15), D70: a VRF with no family gives exactly what a name that does not exist gives
    folder = lab(tmp_path, monkeypatch)
    for vrf in ("NOAF", "NOSUCH"):
        device._RECORD.clear()
        got = vrf_error(lambda: routes(R1, vrf=vrf))
        assert got == (ios_line("R1", vrf, f"% IP routing table vrf {vrf} does not exist", folder)
                       + m34_ios("R1", vrf, f"it said '% IPv6 routing table {vrf} does not exist'", folder))
        assert commands() == [v4(vrf), v6(vrf)]


def test_X158_no_family_made_up(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # D70, 2.2 table row 3: NOAF (as I/12, I/13) is the VrfError of an unknown name
    folder = put(root, "R9", {v4("NOAF"): A.sent4("NOAF"), v6("NOAF"): A.sent6("NOAF")}, monkeypatch)
    e = raises(lambda: routes(R9, vrf="NOAF"))
    assert type(e) is VrfError and e.device == "R9" and e.vrf == "NOAF"
    assert str(e) == (ios_line("R9", "NOAF", "% IP routing table vrf NOAF does not exist", folder)
                      + m34_ios("R9", "NOAF", "it said '% IPv6 routing table NOAF does not exist'", folder))


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X159_only_the_exact_sentence_sends_the_proof(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
                                                       d: str) -> None:
    # X159, 1f-15, 2.2 step 1 [PF70]: the sentence naming another vrf; the sentence and a line that is not blank and
    # not a log line; a refusal with its caret: one record row, nothing IPv6 sent, though the IPv6 file of a readable
    # V6ONLY table waits in the folder; the first two with M38, the refusal word for word (no hint)
    for case in ("V6ONLY sentence of OTHER", "V6ONLY sentence and a line", "V6ONLY refused", "V6ONLY table of OTHER"):
        device._RECORD.clear()
        name = f"{platform} routes {case}"
        folder = place(root, name, monkeypatch)
        got = vrf_error(lambda: routes(dev(name), vrf="V6ONLY"))
        assert commands() == [v4("V6ONLY")], case
        assert got == gold(name, folder)["raises"][1].replace(IOS_OLD, IOS_M38), case
        assert "Nor does" not in got


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X194_other_letters_is_refused(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str, d: str) -> None:
    # X194, 1f-16, F-B29 [PF127]: the device answers in the name as typed (I/08, I/09): two record rows, VrfError
    folder = put(root, d, {v4("v6only"): A.sent4("v6only"), v6("v6only"): A.sent6("v6only")}, monkeypatch)
    got = vrf_error(lambda: routes(mk(d, platform), vrf="v6only"))
    assert got == (ios_line(d, "v6only", "% IP routing table vrf v6only does not exist", folder)
                   + m34_ios(d, "v6only", "it said '% IPv6 routing table v6only does not exist'", folder))
    assert commands() == [v4("v6only"), v6("v6only")]


def test_X194_other_letters_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    folder = lab(tmp_path, monkeypatch, "R1-lower")
    got = vrf_error(lambda: routes(R1, vrf="v6only"))
    assert got == (ios_line("R1", "v6only", "% IP routing table vrf v6only does not exist", folder)
                   + m34_ios("R1", "v6only", "it said '% IPv6 routing table v6only does not exist'", folder))
    assert commands() == [v4("v6only"), v6("v6only")]


@pytest.mark.parametrize("answer, why", [
    (A.v6table("V6Only"), "its first header names the vrf 'V6Only'"),
    (A.v6table("V6Only") + A.v6table("V6ONLY"), "its first header names the vrf 'V6Only'"),
    (A.v6table("default"), "its first header names the vrf 'default'"),
    ("", "it was empty"),
    ("\r\n  \r\n", "it was empty"),
    (A.REFUSED, "it said '% Invalid input detected at '^' marker'"),
    (A.sent6("V6Only"), "it said '% IPv6 routing table V6Only does not exist'"),
    (A.LOG + "\r\n" + A.sent6("V6ONLY"), "it said '% IPv6 routing table V6ONLY does not exist'"),
], ids=["other-spelling", "two-headers-first-wins", "default-header", "empty", "blank-only", "refused",
        "v15-other-name", "log-line-out"])
def test_X195_ipv6_answer_that_proves_nothing(root: Path, monkeypatch: pytest.MonkeyPatch, answer: str,
                                              why: str) -> None:
    # X195, 1f-16, M34 {why6} for IOS [PF115]: a header in other letters proves nothing; the first V3 line decides;
    # an empty answer; a refusal and the V15 line through snapshot._first, its log lines out (READING3 for the
    # log line and for the blank-only answer: M34 takes _first "with its log lines out", and _first of blank lines
    # is "", so "it was empty")
    folder = put(root, "R9", {v4("V6ONLY"): A.sent4("V6ONLY"), v6("V6ONLY"): answer}, monkeypatch)
    got = vrf_error(lambda: routes(R9, vrf="V6ONLY"))
    assert got == (ios_line("R9", "V6ONLY", "% IP routing table vrf V6ONLY does not exist", folder)
                   + m34_ios("R9", "V6ONLY", why, folder))
    assert commands() == [v4("V6ONLY"), v6("V6ONLY")]


def check_not_whole(t: Any, err: str, d: str, vrf: str, why: str) -> None:
    """R-FB1, 1f-17, 2.5: a table with no row, (4,), the reason, M33 once in its VRF form, never a VrfError; an IPv6
    lookup raises M19 quoting the reason."""
    assert len(t) == 0 and t.families == (4,) and t.ipv6_unread == why
    assert warnings_of(err) == [m33(d, vrf, why)]
    assert t.ipv4.lookup(IP("192.0.2.1")) is None
    with pytest.raises(ValueError) as e:
        t.lookup(IP("2001:db8:61::5"))
    assert str(e.value) == (f"The routing table of {d} was not read for IPv6: {why}. lookup(2001:db8:61::5) cannot say "
                            "whether a route exists.")


def test_X196_proved_not_whole_is_an_empty_table(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    # X196, R-FB1 [PF120]: the header names V6ONLY, so V6ONLY is proved; one route line in a form 1b does not read
    folder = put(root, "R9", {v4("V6ONLY"): A.sent4("V6ONLY"), v6("V6ONLY"): A.v6table(routes=A.V6_ROUTES_BAD)},
                 monkeypatch)
    t = routes(R9, vrf="V6ONLY")
    why = u1(folder, "R9", v6("V6ONLY"), A.V6_BAD_N, A.V6_BAD_LINE)
    check_not_whole(t, capsys.readouterr().err, "R9", "V6ONLY", why)
    assert commands() == [v4("V6ONLY"), v6("V6ONLY")]


def test_X196_proved_not_whole_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    folder = lab(tmp_path, monkeypatch)
    f = folder / "R1" / A.slug(v6("V6ONLY"))
    text = f.read_bytes().decode("utf-8")
    pair = "S   2001:DB8:6100::/48 [1/0]\r\n     via Null0, directly connected\r\n"
    assert text.count(pair) == 1
    f.write_bytes(text.replace(pair, A.V6_BAD_LINE + "\r\n").encode("utf-8"))
    n = text.replace(pair, A.V6_BAD_LINE + "\r\n").splitlines().index(A.V6_BAD_LINE) + 1
    t = routes(R1, vrf="V6ONLY")
    check_not_whole(t, capsys.readouterr().err, "R1", "V6ONLY", u1(folder, "R1", v6("V6ONLY"), n, A.V6_BAD_LINE))


def test_X197_blank_and_log_lines_around_the_sentence(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    # X197, 2.2 step 2, R-FB6 [PF125]: the IPv4 sentence with a log line before it and a blank line after it still
    # sends the proof; no M9 for the IPv4 answer; a log line in the IPv6 answer: M9 (V7), and X is read
    four = A.LOG + "\r\n" + A.sent4("V6ONLY") + "\r\n"
    six = A.v6table().replace("C   2001:DB8:61::/64", A.LOG + "\r\nC   2001:DB8:61::/64")
    put(root, "R9", {v4("V6ONLY"): four, v6("V6ONLY"): six}, monkeypatch)
    t = routes(R9, vrf="V6ONLY")
    err = capsys.readouterr().err
    assert [str(r.net) for r in t] == IOS_NETS and t.families == (4, 6)
    assert err.splitlines() == [m9("R9", v6("V6ONLY"), 5, A.LOG)]
    assert commands() == [v4("V6ONLY"), v6("V6ONLY")]


class TableSession:
    """A session that answers from a table, or raises what the table holds. Nothing connects."""

    def __init__(self, d: Device, answers: dict[str, Any], closing: list[str], close_error: Exception | None) -> None:
        self.d, self.answers, self.closing, self.close_error = d, answers, closing, close_error
        self.device = d

    def show(self, command: str) -> device.Output:
        a = self.answers[command]
        if isinstance(a, BaseException):
            raise a
        return device.Output(a, command, self.d)

    def run(self, command: str) -> device.Output:
        return self.show(command)

    def _read(self, command: str, warn: bool = True, **k: Any) -> device.Output:
        return self.show(command)

    def close(self) -> None:
        self.closing.append("close")
        if self.close_error is not None:
            raise self.close_error

    def __enter__(self) -> TableSession:
        return self

    def __exit__(self, *a: object) -> None:
        self.close()


def table_session(monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any],
                  close_error: Exception | None = None) -> list[str]:
    from bogolang import snapshot as snapshot_module
    closing: list[str] = []
    monkeypatch.delenv("BOGO_REPLAY", raising=False)  # the session is this table, not a folder
    for m in (routes_module, snapshot_module):
        monkeypatch.setattr(m, "ssh", lambda d: TableSession(d, answers, closing, close_error))
    return closing


def test_X198_an_exception_of_the_proof_read_is_the_vrf_error(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X198, 1f-18, M34 "reading it failed" [PF126]: the IPv6 read raises OSError("gone."): VrfError, never the
    # OSError; its end full stop removed, so M34 ends in one full stop; live, so no replay tail
    closing = table_session(monkeypatch, {v4("V6ONLY"): A.sent4("V6ONLY"), v6("V6ONLY"): OSError("gone.")})
    e = raises(lambda: routes(R9, vrf="V6ONLY"))
    assert type(e) is VrfError and e.device == "R9" and e.vrf == "V6ONLY"
    assert str(e) == (ios_line("R9", "V6ONLY", "% IP routing table vrf V6ONLY does not exist", None)
                      + m34_ios("R9", "V6ONLY", "reading it failed: OSError: gone", None))
    assert not str(e).endswith("..") and closing == ["close"]


def test_X198_junos_an_exception_of_the_proof_read(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # M34 "Both: reading it failed" on junos too (READING4: X198 names IOS only; 2.6 gives the words to both)
    table_session(monkeypatch, {jt("V6ONLY.inet.0"): A.J2, jt("V6ONLY.inet6.0"): ValueError("bad answer...")})
    got = vrf_error(lambda: routes(SW9, vrf="V6ONLY"))
    assert got == j2_line("SW9", "V6ONLY", None) + m34_j("SW9", "V6ONLY", "reading it failed: ValueError: bad answer",
                                                          None)


@pytest.mark.parametrize("platform, d, answers, vrf", [
    ("iosxe", "R9", {v4("V6ONLY"): A.sent4("V6ONLY")}, "V6ONLY"),
    ("junos", "SW9", {jt("V6ONLY.inet.0"): A.J2}, "V6ONLY")])
def test_X198_keyboard_interrupt_goes_through(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str, d: str,
                                              answers: dict[str, Any], vrf: str) -> None:
    # 1f-18, G8: KeyboardInterrupt and the other BaseExceptions go through, never a VrfError
    six = v6(vrf) if platform == "iosxe" else jt(f"{vrf}.inet6.0")
    table_session(monkeypatch, {**answers, six: KeyboardInterrupt()})
    assert type(raises(lambda: routes(mk(d, platform), vrf=vrf))) is KeyboardInterrupt


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X209_global_names_never_get_the_proof(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str,
                                               d: str) -> None:
    # X209, 1f-15, R-FB11, D78 [PF124]: default, global, all: today's VrfError with M38, today's extra hint, the
    # IPv4 replay tail; no M34; one record row; the IPv6 file (the global table headed default) is not read
    for g, extra in (("default", GLOBAL), ("global", GLOBAL), ("all", ALL)):
        device._RECORD.clear()
        name = f"{platform} routes {g}"
        folder = place(root, name, monkeypatch)
        got = vrf_error(lambda: routes(dev(name), vrf=g))
        assert got == ios_line(d, g, f"% IP routing table vrf {g} does not exist", folder, extra)
        assert commands() == [v4(g)]


def test_X31_no_ipv6_file_one_command_M34_replay_form(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2.2 (X31 changed), 2.8 row 4, 1b-8: under a folder with no file for the IPv6 command: one record row, nothing
    # sent, the words change the same way (M34 in its replay form, with no "under --replay it is the saved file")
    for name in ("iosxe routes V6ONLY no v6 file", "ios routes V6ONLY no v6 file"):
        device._RECORD.clear()
        g = G[name]
        assert g["raises"][0] == "VrfError" and len(g["record"]) == 1
        folder = place(root, name, monkeypatch)
        d = A.SETS[name]["device"]
        got = vrf_error(lambda: routes(dev(name), vrf="V6ONLY"))
        assert got == (ios_line(d, "V6ONLY", "% IP routing table vrf V6ONLY does not exist", folder)
                       + m34_ios(d, "V6ONLY", no_saved(folder, d, v6("V6ONLY")), folder, exists=False))
        assert commands() == [v4("V6ONLY")]


def test_X205_lab_unknown_with_the_ipv6_file_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     root: Path) -> None:
    # X205 last part: on V/R1 with I/15's file removed in a temporary copy: M34 replay form, one record row; on V/SW1
    # NOSUCH (J3): as X200
    folder = lab(tmp_path, monkeypatch)
    (folder / "R1" / A.slug(v6("NOSUCH"))).unlink()
    got = vrf_error(lambda: routes(R1, vrf="NOSUCH"))
    assert got == (ios_line("R1", "NOSUCH", "% IP routing table vrf NOSUCH does not exist", folder)
                   + m34_ios("R1", "NOSUCH", no_saved(folder, "R1", v6("NOSUCH")), folder, exists=False))
    assert commands() == [v4("NOSUCH")]
    device._RECORD.clear()
    got = vrf_error(lambda: routes(SW1, vrf="NOSUCH"))
    assert got == j3_line("SW1", "NOSUCH", JNOT, folder)
    assert commands() == [jt("NOSUCH.inet.0")]


def test_R_FB13_a_listed_name_that_fails_its_proof(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2.4 last bullet, R-FB13: a name vrfs(d) lists that then fails its proof is a VrfError like any other
    folder = put(root, "R9", {"show vrf": A.SHOW_VRF, v4("V6ONLY"): A.sent4("V6ONLY"),
                              v6("V6ONLY"): A.sent6("V6ONLY")}, monkeypatch)
    assert "V6ONLY" in vrfs(R9)
    got = vrf_error(lambda: routes(R9, vrf="V6ONLY"))
    assert got == (ios_line("R9", "V6ONLY", "% IP routing table vrf V6ONLY does not exist", folder)
                   + m34_ios("R9", "V6ONLY", "it said '% IPv6 routing table V6ONLY does not exist'", folder))


# ==================================================================================================
# routes(d, vrf=X) on junos (1f-3, D71, D72)
# ==================================================================================================

def check_junos_v6only(t: Any, err: str) -> None:
    # X161: four IPv6 rows in answer order; the Discard static a discard row; ff02::2 with no next hop, never a
    # receive row (PF79)
    nets = [str(r.net) for r in t]
    assert len(t) == 4 and nets[0] == "2001:db8:61::1/128" and nets[1] == "2001:db8:6100::/48"
    assert IP(nets[2].split("/")[0]).to_python().is_link_local and nets[2].endswith("/128")
    assert nets[3] == "ff02::2/128" and all(r.net.version == 6 for r in t)
    assert "discards the traffic" in str(t.routes[1])
    assert t.routes[3].next_hop is None and "receives" not in str(t.routes[3])
    assert t.families == (4, 6) and t.ipv6_unread == "" and err == ""
    assert len(t.ipv4) == 0 and t.ipv4.lookup(IP("192.0.2.1")) is None


def test_X161_junos_ipv6_only_instance(root: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:
    # X161, 1f-3, 2.3 table row 2: golden the J2 VrfError and one record row; now two record rows and the table
    g = G["junos routes V6ONLY"]
    assert g["raises"][0] == "VrfError" and J2_OLD in g["raises"][1] and len(g["record"]) == 1
    place(root, "junos routes V6ONLY", monkeypatch)
    t = routes(SW9, vrf="V6ONLY")
    check_junos_v6only(t, capsys.readouterr().err)
    assert [str(r.net) for r in t] == A.J6_NETS
    assert commands() == [jt("V6ONLY.inet.0"), jt("V6ONLY.inet6.0")]


def test_X161_junos_ipv6_only_instance_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    lab(tmp_path, monkeypatch)
    t = routes(SW1, vrf="V6ONLY")
    check_junos_v6only(t, capsys.readouterr().err)
    assert commands() == [jt("V6ONLY.inet.0"), jt("V6ONLY.inet6.0")]


@pytest.mark.parametrize("answer, why", [
    (A.J2, "it holds no table"),
    (A.j3(), f"it says '{JNOT}'"),
    (A.j3(""), "it said nothing"),
    ("error: syntax error\r\n", "it said 'error: syntax error'"),
    ("hello\r\n", "the answer is not complete XML"),
    (A.jtable(("Y.inet6.0", A.J6_ROUTES[:1]), ("Z.inet6.0", A.J6_ROUTES[1:2])), "it holds the tables 'Y.inet6.0', "
                                                                                 "'Z.inet6.0'"),
    (A.jtable(("Y.inet6.0", A.J6_ROUTES[:1])), "it holds the table 'Y.inet6.0'"),
], ids=["J2-J2", "J2-J3", "J2-J3-no-text", "J2-refused", "J2-not-xml", "J2-two-other-tables", "J2-one-other-table"])
def test_X162_J2_then_no_proof(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                               answer: str, why: str) -> None:
    # X162, R-FB7, 1f-18, M34 Junos {why6} = U13's {why} [PF127]: made up from J/09, J/11 renamed and the seen forms;
    # READING7: a J3 with no text gives "it said nothing", U13's words since 91.11 R8 (later than the draft)
    # two record rows; the rows of other tables never given
    folder = put(root, "SW9", {jt("NOSUCH6.inet.0"): A.J2, jt("NOSUCH6.inet6.0"): answer}, monkeypatch)
    got = vrf_error(lambda: routes(SW9, vrf="NOSUCH6"))
    assert got == j2_line("SW9", "NOSUCH6", folder) + m34_j("SW9", "NOSUCH6", why, folder)
    assert commands() == [jt("NOSUCH6.inet.0"), jt("NOSUCH6.inet6.0")]
    assert warnings_of(capsys.readouterr().err) == []


def test_X162_junos_no_ipv6_file(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2.8 row 5: J2 saved, no IPv6 file: VrfError J2 + M38 + M34 replay form, one record row
    g = G["junos routes V6ONLY no v6 file"]
    assert g["raises"][0] == "VrfError" and len(g["record"]) == 1
    folder = place(root, "junos routes V6ONLY no v6 file", monkeypatch)
    got = vrf_error(lambda: routes(SW9, vrf="V6ONLY"))
    assert got == j2_line("SW9", "V6ONLY", folder) + m34_j(
        "SW9", "V6ONLY", no_saved(folder, "SW9", jt("V6ONLY.inet6.0")), folder, exists=False)
    assert commands() == [jt("V6ONLY.inet.0")]


def test_X199_junos_other_letters(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X199, 1f-16, D72, 1f-3 step 4 [PF114]: J/14 then J/06 (made up): the table in its real name is no proof; M34
    # names it, then the J1 hint with {same} the table name less ".inet6.0", then the shared-file sentence
    folder = put(root, "SW9", {jt("v6only.inet.0"): A.J2, jt("v6only.inet6.0"): A.V6ONLY6}, monkeypatch)
    got = vrf_error(lambda: routes(SW9, vrf="v6only"))
    assert got == (j2_line("SW9", "v6only", folder)
                   + m34_j("SW9", "v6only", "it holds the table 'V6ONLY.inet6.0'", folder)
                   + " Junos matched the name in other letters: the instance is 'V6ONLY'. To read it, write "
                   'routes(d, vrf="V6ONLY").' + SHARED)
    assert commands() == [jt("v6only.inet.0"), jt("v6only.inet6.0")]


def test_X199_junos_other_letters_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    folder = lab(tmp_path, monkeypatch, "SW1-lower")
    got = vrf_error(lambda: routes(SW1, vrf="v6only"))
    assert got == (j2_line("SW1", "v6only", folder)
                   + m34_j("SW1", "v6only", "it holds the table 'V6ONLY.inet6.0'", folder)
                   + " Junos matched the name in other letters: the instance is 'V6ONLY'. To read it, write "
                   'routes(d, vrf="V6ONLY").' + SHARED)
    assert commands() == [jt("v6only.inet.0"), jt("v6only.inet6.0")]


def test_X199_snapshot_form(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X199 snapshot form (made up, SW9): three record rows; the same words, then part d, no advice (1f-3 step 4)
    name = "junos snapshot v6only"
    assert len(G[name]["record"]) == 2 and J2_OLD in G[name]["raises"][1]
    folder = place(root, name, monkeypatch)
    got = vrf_error(lambda: snapshot(SW9, vrfs=["v6only"]))
    assert got == (j2_line("SW9", "v6only", folder)
                   + m34_j("SW9", "v6only", "it holds the table 'V6ONLY.inet6.0'", folder)
                   + " Junos matched the name in other letters: the instance is 'V6ONLY'. To read it, write "
                   'routes(d, vrf="V6ONLY").' + SHARED + SNAP)
    assert commands() == [A.J["ROUTES"], jt("v6only.inet.0"), jt("v6only.inet6.0")]


@pytest.mark.parametrize("source", ["made", "lab"])
def test_X200_junos_J3_sends_nothing_ipv6(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root: Path,
                                          source: str) -> None:
    # X200, D71, 1f-3 step 1 [PF70, PF113, PF121]: J3 (J/10): today's J3 VrfError with M38, one record row, nothing
    # IPv6 sent though the folder holds the J3 answer of NOSUCH.inet6.0 (J/11)
    if source == "lab":
        folder, d = lab(tmp_path, monkeypatch), "SW1"
    else:
        folder, d = place(root, "junos routes NOSUCH", monkeypatch), "SW9"
    got = vrf_error(lambda: routes(mk(d, "junos"), vrf="NOSUCH"))
    assert got == j3_line(d, "NOSUCH", JNOT, folder)
    assert J3_OLD not in got and commands() == [jt("NOSUCH.inet.0")]


def test_X201_proved_junos_table_not_whole(root: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    # X201, R-FB1 [PF120]: J2, then a readable V6ONLY.inet6.0 holding a route with no rt-entry (made up from J/05):
    # no row, (4,), U11, M33 once; never a VrfError
    six = A.jtable(("V6ONLY.inet6.0", [A.J6_ROUTES[0], A.J6_NO_ENTRY, A.J6_ROUTES[3]]))
    folder = put(root, "SW9", {jt("V6ONLY.inet.0"): A.J2, jt("V6ONLY.inet6.0"): six}, monkeypatch)
    t = routes(SW9, vrf="V6ONLY")
    c = jt("V6ONLY.inet6.0")
    why = (f"the table V6ONLY.inet6.0 of the answer to '{c}' holds a route Bogolang cannot read, destination "
           f"'2001:db8:6100::/48'; under --replay this answer is the saved file {p(folder, 'SW9', c)}")
    check_not_whole(t, capsys.readouterr().err, "SW9", "V6ONLY", why)
    assert commands() == [jt("V6ONLY.inet.0"), c]


def test_X210_junos_global_names_never_get_the_proof(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X210, 1f-15, R-FB11, D78 [PF124]: default and global: J2 + M38 + J-b + the IPv4 tail, no M34, one record row,
    # the readable IPv6 file of that name not read; master: its saved J3 (tests/junos_real/vrf/table_master_error.txt)
    for g in ("default", "global"):
        device._RECORD.clear()
        folder = place(root, f"junos routes {g}", monkeypatch)
        assert vrf_error(lambda: routes(SW9, vrf=g)) == j2_line("SW9", g, folder, GLOBAL)
        assert commands() == [jt(f"{g}.inet.0")]
    device._RECORD.clear()
    folder = place(root, "junos routes master", monkeypatch)
    assert vrf_error(lambda: routes(SW9, vrf="master")) == j3_line("SW9", "master", JNOT, folder, GLOBAL)
    assert commands() == [jt("master.inet.0")]


def test_R_FB14_junos_close_error_after_a_proof_read(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-3 step 3, R-FB14 (READING1): the close() error of the session after a proof read.
    # 2026-12-15, merge of 1f-b: READING1 ruled by the orchestrator (reversible by the owner): R-FB14 follows C5 of
    # DESIGN.md 91.11, as on IOS. After a GOOD proof read the close() error is raised, as 0.3.0 raised it; after an
    # IPv6 failure it is added to the reason. The test first expected "no VrfError, no row, (4,), the error in
    # ipv6_unread, never raised, one M33 line"; it now expects the raise.
    closing = table_session(monkeypatch, {jt("V6ONLY.inet.0"): A.J2, jt("V6ONLY.inet6.0"): A.V6ONLY6},
                            close_error=OSError("the link went down"))
    e = raises(lambda: routes(SW9, vrf="V6ONLY"))
    assert type(e) is OSError and str(e) == "the link went down"
    assert closing == ["close"]


def test_R_FB14_ios_close_error_after_a_proof_read(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2026-12-15, merge of 1f-b: the IOS side of the same ruling (C5 of 91.11): raised after a good proof read
    table_session(monkeypatch, {v4("V6ONLY"): A.sent4("V6ONLY"), v6("V6ONLY"): A.v6table()},
                  close_error=OSError("the link went down"))
    assert type(raises(lambda: routes(R9, vrf="V6ONLY"))) is OSError


# ==================================================================================================
# NX-OS and ASA (2.7, G12, D75)
# ==================================================================================================

def test_X206_nxos_words_unchanged(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X206 [PF121]: the NX-OS "no line" sentence keeps the old hint, no M34, one record row, nothing IPv6 sent
    # though IPv6 answers wait in the folder; the same for the IOS sentence given to an nxos device
    for name in ("nxos routes NOSUCH", "nxos routes V6ONLY", "nxos routes EMPTY", "nxos snapshot EMPTY"):
        device._RECORD.clear()
        folder = place(root, name, monkeypatch)
        got = outcome(name)
        assert got == gold(name, folder)
        assert IOS_OLD in got["raises"][1] and IOS_M38 not in got["raises"][1] and "Nor does" not in got["raises"][1]
        assert not any("ipv6" in r[1] for r in got["record"])


# ==================================================================================================
# snapshot(d, vrfs=[...]) (1f-7, R-FB15)
# ==================================================================================================

def is6(r: Any) -> bool:
    return ":" in r["network"]


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X170_snapshot_with_an_ipv6_only_vrf(root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                             capsys: pytest.CaptureFixture[str], platform: str, d: str) -> None:
    # X170, 1f-7, 2.5 [PF117]: ten record rows in the order (1) to (10): the proof at V6ONLY's IPv4 place, never sent
    # again; V6ONLY's table its IPv6 rows only, each with vrf V6ONLY; (4, 6); version 3; reloaded equal. Everything
    # else is the snapshot of BLUE alone at 33b9673 (golden): nothing else moved
    name = f"{platform} snapshot BLUE V6ONLY"
    assert G[name]["raises"][0] == "VrfError"
    place(root, name, monkeypatch)
    s = snapshot(dev(name), vrfs=["BLUE", "V6ONLY"])
    assert capsys.readouterr().err == ""
    assert commands() == A.X170_ORDER
    assert all(e.ok for e in device.record())
    assert s.families == (4, 6) and s.ipv6_unread == "" and list(s.vrf_routes) == ["BLUE", "V6ONLY"]
    six = s.vrf_routes["V6ONLY"]
    assert len(six) == 4 and all(is6(r) and r["vrf"] == "V6ONLY" for r in six)
    assert [f"{r['network']}/{r['prefix_length']}".lower() for r in six] == IOS_NETS
    g = G[f"{platform} snapshot BLUE"]["result"]  # the snapshot of BLUE alone, 33b9673
    got = shape(s)
    assert got["routes"] == g["routes"] and got["vrf_routes"]["BLUE"] == g["vrf_routes"]["BLUE"]
    assert got["interfaces"] == g["interfaces"] and got["neighbors"] == g["neighbors"]
    f = tmp_path / "s.json"
    s.save(str(f))
    j = json.loads(f.read_text(encoding="utf-8"))
    assert j["version"] == 3 and j["families"] == [4, 6] and len(j["vrfs"]["V6ONLY"]) == 4
    assert load_snapshot(str(f)) == s


def test_X202_earlier_ipv6_part_not_read(root: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    # X202, G9 [PF118]: (8) show ipv6 route refused: (4,), its U6 reason, V6ONLY's table empty, the proof command
    # still in the record at its place, (9) and (10) not sent, eight record rows, one M35 line, no M33
    place(root, "iosxe snapshot BLUE V6ONLY", monkeypatch, {V6G: A.REFUSED})
    s = snapshot(R9, vrfs=["BLUE", "V6ONLY"])
    why = "the device refused 'show ipv6 route': % Invalid input detected at '^' marker"
    assert commands() == A.X170_ORDER[:8]
    assert s.families == (4,) and s.ipv6_unread == why
    assert s.vrf_routes["V6ONLY"] == [] and not any(is6(r) for r in s.vrf_routes["BLUE"])
    assert rows(s.vrf_routes["BLUE"]) == G["iosxe snapshot BLUE"]["result"]["vrf_routes"]["BLUE"][:len(
        s.vrf_routes["BLUE"])] and s.vrf_routes["BLUE"]
    assert capsys.readouterr().err.splitlines() == [m35("R9", why)]


def test_X207_proved_vrf_not_whole_ends_the_ipv6_side(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    # X207, 1f-5, 1f-7, R-FB1, R-FB15 [PF122]: vrfs=["V6ONLY", "BLUE"], V6ONLY's answer (4) with one unread route
    # line: send order (1), (3), (4), (2), (5) to (9); (10) in the folder and not sent; V6ONLY read after the global
    # table and the interfaces (P3) ends the IPv6 side: (4,), the U1 reason, M35 once, no M33
    folder = place(root, "iosxe snapshot BLUE V6ONLY", monkeypatch, {v6("V6ONLY"): A.v6table(routes=A.V6_ROUTES_BAD)})
    s = snapshot(R9, vrfs=["V6ONLY", "BLUE"])
    o = A.X170_ORDER
    assert commands() == [o[0], o[2], o[3], o[1], o[4], o[5], o[6], o[7], o[8]]
    why = u1(folder, "R9", v6("V6ONLY"), A.V6_BAD_N, A.V6_BAD_LINE)
    assert s.families == (4,) and s.ipv6_unread == why
    assert capsys.readouterr().err.splitlines() == [m35("R9", why)]
    assert s.vrf_routes["V6ONLY"] == [] and s.vrf_routes["BLUE"] and not any(is6(r) for r in s.vrf_routes["BLUE"])
    assert list(s.vrf_routes) == ["V6ONLY", "BLUE"]


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X204_failed_proof_in_a_snapshot_is_judged_at_once(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                           platform: str, d: str) -> None:
    # X204, 1f-7, R-FB15 [PF123]: exactly three record rows; nothing after the proof (not BLUE, not CDP, not the
    # configuration, though their answers wait in the folder); part d, no advice under --replay
    name = f"{platform} snapshot NOSUCH BLUE"
    assert len(G[name]["record"]) == 2
    folder = place(root, name, monkeypatch)
    got = vrf_error(lambda: snapshot(dev(name), vrfs=["NOSUCH", "BLUE"]))
    assert got == (ios_line(d, "NOSUCH", "% IP routing table vrf NOSUCH does not exist", folder)
                   + m34_ios(d, "NOSUCH", "it said '% IPv6 routing table NOSUCH does not exist'", folder) + SNAP)
    assert commands() == [V4G, v4("NOSUCH"), v6("NOSUCH")]


def test_X203_junos_snapshot_with_an_ipv6_only_instance(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    # X203, 1f-7 [PF117]: eight record rows in send order; V6ONLY's table its IPv6 rows only; BOGO-A's IPv6 part J2,
    # no row (P7a); (4, 6); nothing on standard error; the rest as the snapshot of BOGO-A alone at 33b9673
    assert G["junos snapshot V6ONLY BOGO-A"]["raises"][0] == "VrfError"
    place(root, "junos snapshot V6ONLY BOGO-A", monkeypatch)
    s = snapshot(SW9, vrfs=["V6ONLY", "BOGO-A"])
    assert capsys.readouterr().err == ""
    assert commands() == A.X203_ORDER
    assert s.families == (4, 6) and list(s.vrf_routes) == ["V6ONLY", "BOGO-A"]
    six = s.vrf_routes["V6ONLY"]
    assert [r["vrf"] for r in six] == ["V6ONLY"] * 4 and all(is6(r) for r in six)
    g = G["junos snapshot BOGO-A"]["result"]
    got = shape(s)
    assert got["routes"] == g["routes"] and got["vrf_routes"]["BOGO-A"] == g["vrf_routes"]["BOGO-A"]
    assert not any(is6(r) for r in s.vrf_routes["BOGO-A"])
    f = tmp_path / "s.json"
    s.save(str(f))
    assert load_snapshot(str(f)) == s


def test_X208_junos_failed_proof_in_a_snapshot(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X208, R-FB15 [PF123]: J2 then J2: three record rows, nothing after the proof sent (LLDP, interfaces and
    # configuration wait in the folder); part d, no advice under --replay
    assert len(G["junos snapshot NOSUCH6"]["record"]) == 2
    folder = place(root, "junos snapshot NOSUCH6", monkeypatch)
    got = vrf_error(lambda: snapshot(SW9, vrfs=["NOSUCH6"]))
    assert got == j2_line("SW9", "NOSUCH6", folder) + m34_j("SW9", "NOSUCH6", "it holds no table", folder) + SNAP
    assert commands() == [A.J["ROUTES"], jt("NOSUCH6.inet.0"), jt("NOSUCH6.inet6.0")]


def test_1f_7_never_M33_from_a_snapshot_and_proof_once(root: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    # 1f-6 kept, 1f-7: a proved VRF of a snapshot under a folder with the IPv6 global table missing: G9, its rows not
    # kept, one M35 and never M33; the proof sent once, at its place
    folder = place(root, "iosxe snapshot BLUE V6ONLY", monkeypatch, {V6G: None})
    s = snapshot(R9, vrfs=["V6ONLY"])
    why = u8(folder, "R9", V6G)
    assert s.families == (4,) and s.ipv6_unread == why and s.vrf_routes == {"V6ONLY": []}
    assert capsys.readouterr().err.splitlines() == [m35("R9", why)]
    assert commands().count(v6("V6ONLY")) == 1 and commands()[:3] == [V4G, v4("V6ONLY"), v6("V6ONLY")]


# ==================================================================================================
# Old replay folders (2.8, R-FB3, R-FB9, R-FB10): X205
# ==================================================================================================

@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X205_form_a_snapshot_of_vrfs(root: Path, monkeypatch: pytest.MonkeyPatch, platform: str, d: str) -> None:
    # X205 form (a) [PF119]: golden: the snapshot worked, without V6ONLY; now vrfs(d) lists V6ONLY and the snapshot
    # fails with the replay RuntimeError (not a VrfError) of the IPv4 command, its record row marked as an error
    # (READING6: "marked as an error" read as ok False with the error's words, as device._read records it)
    name = f"{platform} old folder snapshot"
    assert list(G[name]["result"]["vrf_routes"]) == ["BLUE"]
    folder = place(root, name, monkeypatch)
    names = vrfs(dev(name))
    assert names == ["BLUE", "V6ONLY"]
    e = raises(lambda: snapshot(dev(name), vrfs=names))
    want = replay_missing(folder, d, v4("V6ONLY"))
    assert type(e) is RuntimeError and str(e) == want
    assert record() == [[d, "show vrf", True, ""], [d, V4G, True, ""], [d, v4("BLUE"), True, ""],
                        [d, v4("V6ONLY"), False, want]]


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X205_form_a_loop_over_vrfs(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                                    platform: str, d: str) -> None:
    # X205, R-FB10: the loop: BLUE read as under an old folder (U8, one M33 line), then the same RuntimeError
    name = f"{platform} old folder loop"
    assert len(G[name]["result"]) == 1
    folder = place(root, name, monkeypatch)
    got: list[Any] = []
    e = raises(lambda: [got.append(routes(dev(name), vrf=n)) for n in vrfs(dev(name))])
    assert type(e) is RuntimeError and str(e) == replay_missing(folder, d, v4("V6ONLY"))
    assert len(got) == 1 and got[0].families == (4,)
    assert capsys.readouterr().err.splitlines() == [m33(d, "BLUE", u8(folder, d, v6("BLUE")))]
    assert commands() == ["show vrf", v4("BLUE"), v4("V6ONLY")]


def test_X205_form_a_junos(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X205 form (a), Junos: the list, the global answer, then table V6ONLY.inet.0 marked as an error
    assert list(G["junos old folder snapshot"]["result"]["vrf_routes"]) == ["BOGO-A"]
    folder = place(root, "junos old folder snapshot", monkeypatch)
    names = vrfs(SW9)
    assert names == ["V6ONLY", "BOGO-A"]
    e = raises(lambda: snapshot(SW9, vrfs=names))
    want = replay_missing(folder, "SW9", jt("V6ONLY.inet.0"))
    assert type(e) is RuntimeError and str(e) == want
    assert record() == [["SW9", A.J["VRFS"], True, ""], ["SW9", A.J["ROUTES"], True, ""],
                        ["SW9", jt("V6ONLY.inet.0"), False, want]]
    device._RECORD.clear()
    place(root, "junos old folder loop", monkeypatch)
    e = raises(lambda: [routes(SW9, vrf=n) for n in vrfs(SW9)])
    assert type(e) is RuntimeError and "Replay mode has no saved output for 'show route active-path table V6ONLY" \
                                       ".inet.0 | display xml'." in str(e)


@pytest.mark.parametrize("platform, d", IOS_PLATFORMS)
def test_X205_form_b(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], platform: str,
                     d: str) -> None:
    # X205 form (b), 2.8: the IPv4 answer of V6ONLY saved, no IPv6 file: the VrfError of 2.8 word for word, four
    # record rows, the IPv6 command not sent and not recorded (1b-8); from the loop the same without part d
    name = f"{platform} old folder b snapshot"
    folder = place(root, name, monkeypatch)
    want = (ios_line(d, "V6ONLY", "% IP routing table vrf V6ONLY does not exist", folder)
            + m34_ios(d, "V6ONLY", no_saved(folder, d, v6("V6ONLY")), folder, exists=False))
    assert vrf_error(lambda: snapshot(dev(name), vrfs=vrfs(dev(name)))) == want + SNAP
    assert commands() == ["show vrf", V4G, v4("BLUE"), v4("V6ONLY")]
    device._RECORD.clear()
    place(root, f"{platform} old folder b loop", monkeypatch)
    folder = Path(os.environ["BOGO_REPLAY"])
    want = (ios_line(d, "V6ONLY", "% IP routing table vrf V6ONLY does not exist", folder)
            + m34_ios(d, "V6ONLY", no_saved(folder, d, v6("V6ONLY")), folder, exists=False))
    assert vrf_error(lambda: [routes(dev(name), vrf=n) for n in vrfs(dev(name))]) == want
    capsys.readouterr()


def test_X205_form_b_words_of_2_8(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2.8 form (b), the two examples word for word, {folder} the test's folder
    folder = place(root, "iosxe old folder b snapshot", monkeypatch)
    f = str(folder)
    s = os.sep
    assert vrf_error(lambda: snapshot(R9, vrfs=vrfs(R9))) == (
        "R9 has no vrf 'V6ONLY', or did not answer 'show ip route vrf V6ONLY' with its table: the answer holds no line "
        "'Routing Table: V6ONLY'. It said: '% IP routing table vrf V6ONLY does not exist'. vrfs(d) lists the vrfs of "
        "a device that have an IPv4 or an IPv6 table; a vrf name is case-sensitive. Under --replay this answer is the "
        f"saved file {f}{s}R9{s}show_ip_route_vrf_v6only.txt. Nor does the answer to 'show ipv6 route vrf V6ONLY' "
        "prove an IPv6 table of the vrf 'V6ONLY': there is no saved answer for it under --replay (the file needed is "
        f"{f}{s}R9{s}show_ipv6_route_vrf_v6only.txt). snapshot() returned nothing.")
    folder = place(root, "junos old folder b snapshot", monkeypatch)
    f = str(folder)
    assert vrf_error(lambda: snapshot(SW9, vrfs=vrfs(SW9))) == (
        "SW9 answered 'show route active-path table V6ONLY.inet.0 | display xml' with no table 'V6ONLY.inet.0' and no "
        "error: the routing instance 'V6ONLY' may exist with no IPv4 table, or with one that holds no route now. "
        "vrfs(d) lists the routing instances that have an IPv4 or an IPv6 table. Under --replay this answer is the "
        f"saved file {f}{s}SW9{s}show_route_active_path_table_v6only_inet_0_display_xml.txt. Nor does the answer to "
        "'show route active-path table V6ONLY.inet6.0 | display xml' hold the table 'V6ONLY.inet6.0': there is no "
        "saved answer for it under --replay (the file needed is "
        f"{f}{s}SW9{s}show_route_active_path_table_v6only_inet6_0_display_xml.txt). snapshot() returned nothing.")
    assert commands()[-3:] == [A.J["VRFS"], A.J["ROUTES"], jt("V6ONLY.inet.0")]


def test_2_8_form_a_words_of_the_contract(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2.8 form (a), the two examples word for word; the same words from routes(d, vrf="V6ONLY") (no part d)
    folder = place(root, "iosxe old folder snapshot", monkeypatch)
    s = os.sep
    e = raises(lambda: routes(R9, vrf="V6ONLY"))
    assert type(e) is RuntimeError and str(e) == ("Replay mode has no saved output for 'show ip route vrf V6ONLY'. The "
                                                  f"file needed is {folder}{s}R9{s}show_ip_route_vrf_v6only.txt.")
    folder = place(root, "junos old folder snapshot", monkeypatch)
    e = raises(lambda: routes(SW9, vrf="V6ONLY"))
    assert type(e) is RuntimeError and str(e) == (
        "Replay mode has no saved output for 'show route active-path table V6ONLY.inet.0 | display xml'. The file "
        f"needed is {folder}{s}SW9{s}show_route_active_path_table_v6only_inet_0_display_xml.txt.")


# ==================================================================================================
# Live: the advice of part d, and --save-replay (R-FB4, rule 12.2 item 17)
# ==================================================================================================

class FakeConn:
    """A netmiko connection that answers from a table. Nothing leaves the machine."""
    answers: dict[str, str] = {}
    sent: list[str] = []

    def __init__(self, **kw: Any) -> None:
        pass

    def enable(self) -> None:
        pass

    def send_command(self, command: str, **kw: Any) -> str:
        FakeConn.sent.append(command)
        return FakeConn.answers.get(command, f"output of {command}\n")

    def read_channel(self) -> str:
        return ""

    def disconnect(self) -> None:
        pass


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-15T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeConn)
    monkeypatch.setattr(FakeConn, "answers", {})
    monkeypatch.setattr(FakeConn, "sent", [])
    login = json.dumps({"user": "ops", "password": "made-up-in-test"})  # a made-up login of the test
    monkeypatch.setattr(keyring, "get_password", lambda service, profile: login)
    clock = {"t": 0.0}
    monkeypatch.setattr(device, "time", SimpleNamespace(monotonic=lambda: clock["t"],
                                                        sleep=lambda s: clock.update(t=clock["t"] + s)))

    def no_keyboard(*a: object) -> str:
        raise AssertionError("the keyboard was asked")

    monkeypatch.setattr("builtins.input", no_keyboard)
    monkeypatch.setattr("getpass.getpass", no_keyboard)
    return tmp_path


def test_live_snapshot_failed_proof_gives_the_advice(live: Path) -> None:
    # READING9. 1f-7, 2.6 order (not a case of 3.4, which all run under --replay): live, a failed IOS proof in a
    # snapshot ends with part d then the advice on a name typed wrong, as the "no line" VrfError does today; no
    # replay tail
    FakeConn.answers = {V4G: A.LAB_IP_ROUTE, v4("NOSUCH"): A.sent4("NOSUCH"), v6("NOSUCH"): A.sent6("NOSUCH")}
    got = vrf_error(lambda: snapshot(R9, vrfs=["NOSUCH", "BLUE"]))
    assert got == (ios_line("R9", "NOSUCH", "% IP routing table vrf NOSUCH does not exist", None)
                   + m34_ios("R9", "NOSUCH", "it said '% IPv6 routing table NOSUCH does not exist'", None)
                   + SNAP + ADVICE)
    assert [c for c in FakeConn.sent if c.startswith("show ")][-3:] == [V4G, v4("NOSUCH"), v6("NOSUCH")]


def test_save_replay_two_files_and_the_shared_file_warning(live: Path, monkeypatch: pytest.MonkeyPatch,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    # 2.2 (X31 changed): under --save-replay an unknown VRF saves two files; rule 12.2 item 17: a second name of one
    # slug prints the warning on shared saved files for the IPv6 file too (and for the IPv4 file, as today)
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {v4("V6ONLY"): A.sent4("V6ONLY"), v6("V6ONLY"): A.v6table(),
                        v4("v6only"): A.sent4("v6only"), v6("v6only"): A.sent6("v6only")}
    assert len(routes(R9, vrf="V6ONLY")) == 4
    capsys.readouterr()
    vrf_error(lambda: routes(R9, vrf="v6only"))
    assert (save / "R9" / A.slug(v4("v6only"))).is_file() and (save / "R9" / A.slug(v6("v6only"))).is_file()
    assert [c for c in commands() if c.startswith("show ")] == [v4("V6ONLY"), v6("V6ONLY"), v4("v6only"),
                                                                 v6("v6only")]
    warn = [x for x in warnings_of(capsys.readouterr().err) if "replaces the one of the vrf 'V6ONLY'" in x]
    assert [str(save / "R9" / A.slug(c)) in x for x, c in zip(warn, (v4("v6only"), v6("v6only")))] == [True, True]
