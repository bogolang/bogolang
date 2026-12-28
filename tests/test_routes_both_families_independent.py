"""Independent tests of step 1b of 0.4.0: one routing table of both families on ios and iosxe.

Written from the contract only (DESIGN.md 91.2 sections 0, 1, 2, 5, 8, 9, 10, 11, 12, 13, 14; 91.4
ruling T1 and T6.1; 91.5 R7, R8), by a worker who never read the code of step 1b. The builder may
not edit this file: a disagreement goes to the orchestrator with both readings. The readings taken
where the contract can be read two ways are listed in the notes of the test writer, kept outside the
repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): what 0.3.0 did and 1b must keep. They compare with
  tests/routes6_golden/today.json, captured once at 2e904ce by tests/routes6_golden/capture.py. They
  pass today and must pass after the build.
- NEW (every other test): the behaviour of 1b. They fail today.

Every test names its case (X25 to X74, X94 to X102 of 91.2 section 11 and 91.4 T1) or its rule, and
the planted faults it catches (PF, section 12). Nothing is contacted: saved answers under
BOGO_REPLAY, or a fake netmiko.ConnectHandler. The lab answers in tests/routes6_golden/lab are of a
virtual IOS XE 26.02.1 router (91.4 T1), document ranges only; the other forms are made up from the
maker's pages as the contract says.
"""
from __future__ import annotations

import json
import os
import pickle
import base64
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import keyring
import netmiko
import pytest
from netmiko.exceptions import ReadTimeout

from bogolang import device
from bogolang.device import Device, ssh
from bogolang.net import IP, Net
from bogolang.routes import Route, RouteTable, routes
from bogolang.snapshot import snapshot

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "routes6_golden"
LAB = GOLDEN / "lab" / "R1"
VRF_GOLDEN = TESTS / "vrf_golden" / "answers"
TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))

R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("192.0.2.102"), platform="ios")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")

V4, V6 = "show ip route", "show ipv6 route"
A6 = IP("2001:db8::1")      # an IPv6 address no test table holds
A4 = IP("192.0.2.1")


def v4vrf(x: str) -> str:
    return f"show ip route vrf {x}"


def v6vrf(x: str) -> str:
    return f"show ipv6 route vrf {x}"


# --- the answers ----------------------------------------------------------------------------------

def lab(name: str) -> str:
    return (LAB / name).read_text(encoding="utf-8")


IOS4 = lab("show_ip_route.txt")
BLUE4 = lab("show_ip_route_vrf_blue.txt")
LAB6 = lab("show_ipv6_route.txt")
LAB6_BLUE = lab("show_ipv6_route_vrf_blue.txt")


def ipv4_vrf(name: str) -> str:
    return BLUE4.replace("Routing Table: BLUE", f"Routing Table: {name}")


HDR = "IPv6 Routing Table - {name} - {n} entries"
# F-A1: the Codes line and three legend lines (17.03), or six (16.06 and 16.09, the last line differs).
# The words of the legend lines are made up in the form V4 reads [READING 13].
LEG17 = ["Codes: C - Connected, L - Local, S - Static, U - Per-user Static route",
         "       B - BGP, R - RIP, H - NHRP, HG - NHRP registered",
         "       Hg - NHRP registration summary, HE - NHRP External, I1 - ISIS L1",
         "       I2 - ISIS L2, IA - ISIS interarea, IS - ISIS summary, D - EIGRP"]
_LEG16 = ["Codes: C - Connected, L - Local, S - Static, U - Per-user Static route",
          "       B - BGP, HA - Home Agent, MR - Mobile Router, R - RIP",
          "       H - NHRP, I1 - ISIS L1, I2 - ISIS L2, IA - ISIS interarea",
          "       IS - ISIS summary, D - EIGRP, EX - EIGRP external, NM - NEMO",
          "       ND - ND Default, NDp - ND Prefix, DCE - Destination, NDr - Redirect",
          "       O - OSPF Intra, OI - OSPF Inter, OE1 - OSPF ext 1, OE2 - OSPF ext 2"]
LEG1606 = _LEG16 + ["       ON1 - OSPF NSSA ext 1, ON2 - OSPF NSSA ext 2, la - LISP alt"]
LEG1609 = _LEG16 + ["       ON1 - OSPF NSSA ext 1, ON2 - OSPF NSSA ext 2, a - Application"]
FF = ["L   FF00::/8 [0/0]", "     via Null0, receive"]
FF_STR = "L ff00::/8 receives the traffic itself, Null0"
ROUTE_LINE = re.compile(r"^[A-Za-z]{1,3}[0-9]?\s+[0-9A-Fa-f:]+/\d{1,3}\s+\[")

RA, VA = "S   2001:DB8:5::/48 [1/0]", "     via 2001:DB8::5"
RB, VB = "S   2001:DB8:6::/48 [1/0]", "     via 2001:DB8::6"
RC, VC = "S   2001:DB8:7::/48 [1/0]", "     via 2001:DB8::7"
UNK, UNK2 = "this is not a route", "neither is this line"
CARET = "                         ^\n% Invalid input detected at '^' marker.\n"
INVALID = "% Invalid input detected at '^' marker."
LOG_IOS = "*Dec  8 10:01:02.345: %LINK-3-UPDOWN: Interface GigabitEthernet0/0/1, changed state to up"


def v6(lines: list[str], n: int | None = None, name: str = "default", legend: list[str] = LEG17) -> str:
    """The header (line 1), the legend (lines 2 to 5 with LEG17), the routes (from line 6 with LEG17).
    n: the count of the header, by default the number of route lines given."""
    if n is None:
        n = sum(1 for x in lines if ROUTE_LINE.match(x))
    return "\n".join([HDR.format(name=name, n=n), *legend, *lines]) + "\n"


FA1 = v6(FF)  # F-A1, 17.03 form
# X37 and X71: the same answer as tests/routes6_golden/capture.py (the golden of Output.table())
X37_V6 = """\
IPv6 Routing Table - default - 3 entries
Codes: C - Connected, L - Local, S - Static, U - Per-user Static route
       B - BGP, R - RIP, H - NHRP, HG - NHRP registered
       Hg - NHRP registration summary, HE - NHRP External, I1 - ISIS L1
C   2001:DB8:1::/64 [0/0]
     via GigabitEthernet0/0.100, directly connected
O   2001:DB8:2::/64 [110/2]
     via FE80::2, Port-channel1
L   FF00::/8 [0/0]
     via Null0, receive
"""


# --- the words of section 8 (with 91.4 T6.1) --------------------------------------------------------

def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def saved(root: Path | str, name: str, command: str) -> str:
    return str(Path(root) / name / (slug(command) + ".txt"))


def put(root: Path, name: str, command: str, text: str) -> Path:
    (root / name).mkdir(parents=True, exist_ok=True)
    p = root / name / f"{slug(command)}.txt"
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


def n_of(text: str, line: str, nth: int = 1) -> int:
    """N: the line number from 1, with str.splitlines() of the answer as received."""
    found = [i + 1 for i, x in enumerate(text.splitlines()) if x == line]
    assert len(found) >= nth, f"the test answer must hold {line!r}"
    return found[nth - 1]


def shown(line: str) -> str:
    """LINE of 90.61 2.5 (G6): spaces at the end removed, cut at 120 with ... after a cut one."""
    s = line.rstrip()
    return s if len(s) <= 120 else s[:120] + "..."


def more(k: int) -> str:
    return "" if k == 0 else f", and {k} more"  # 91.4 T6.1


def rs(root: Path | str, name: str, command: str) -> str:
    """The replay ending of U1 to U5 and U7."""
    return f"; under --replay this answer is the saved file {saved(root, name, command)}"


def u1(c: str, n: int, line: str, k: int = 0) -> str:
    return f"line {n} of the answer to '{c}' is a line Bogolang does not read in an IPv6 routing table: '{shown(line)}'{more(k)}"


def u2(c: str, n: int, line: str, k: int = 0) -> str:
    return f"line {n} of the answer to '{c}' is an IPv6 route that no via line follows: '{shown(line)}'{more(k)}"


def u3(c: str, n: int, line: str, k: int = 0) -> str:
    return f"line {n} of the answer to '{c}' is a via line under no IPv6 route: '{shown(line)}'{more(k)}"


def u4(c: str, name: str, first: str | None) -> str:
    if first is None:
        return f"the answer to '{c}' was empty"
    # READING 3: NAME is filled in, N stays the letter N
    return f"the answer to '{c}' holds no line 'IPv6 Routing Table - {name} - N entries'; it said: '{shown(first)}'"


def u5(c: str, k: int, j: int) -> str:
    return f"the answer to '{c}' counts {k} entries in its first line, and Bogolang read {j} routes"


def u7(c: str, n: int, y: str, x: str) -> str:
    return f"line {n} of the answer to '{c}' is the IPv6 table of '{y}', not of '{x}' (a vrf name is case-sensitive)"


def u7b(c: str, y: str, x: str) -> str:
    return f"the answer to '{c}' names the vrf '{y}', not '{x}'"


def u8(c: str, path: str) -> str:
    return (f"there is no saved answer for '{c}' under --replay (the file needed is {path}; save the answers again "
            "with --save-replay to see the IPv6 routes)")


U10 = "it is the table of a snapshot, and snapshot() reads the IPv4 routes only in this version"


def m33(d: Device, reason: str, vrf: str | None = None) -> str:
    what = "the IPv6 routing table" if vrf is None else f"the IPv6 routing table of the vrf '{vrf}'"
    return f"warning: {d.name}: {what} was not read: {reason}. The IPv4 table is given; an IPv6 lookup on it is an error."


def m19_device(d: Device, reason: str, call: str) -> str:
    # READING 4: A in lookup(A) is the address as str(IP) prints it
    tail = "Its IPv6 routes cannot be given." if call == "ipv6" else f"{call} cannot say whether a route exists."
    return f"The routing table of {d.name} was not read for IPv6: {reason}. {tail}"


def m19_snapshot(d: Device, reason: str, call: str) -> str:
    tail = "Its IPv6 routes cannot be given." if call == "ipv6" else f"{call} cannot say whether a route exists."
    return f"The routing table built from a snapshot of {d.name} was not read for IPv6: {reason}. {tail}"


def m19_part(d: Device, held: int, call: str) -> str:
    other = 6 if held == 4 else 4
    return (f"This table holds the IPv{held} routes of {d.name} only (t.ipv{held}). {call} cannot say whether an "
            f"IPv{other} route exists; use the whole table.")


def m19_hand(families: str, call: str, v: int, reason: str = "") -> str:
    end = f": {reason}." if reason else "."
    return f"This table was built with families {families}. {call} cannot say whether an IPv{v} route exists{end}"


M19H = ("RouteTable: families=(4,) needs ipv6_unread, the reason the IPv6 routes are not there. Give it, or "
        "leave families out.")


def m9(d: Device, c: str, n: int, line: str) -> str:
    return (f"warning: {d.name} printed a log message inside its answer to '{c}', line {n}; it is not part of the "
            f"table: '{shown(line)}'")


# --- helpers --------------------------------------------------------------------------------------

def route(r: Route) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def fam(t: Any, v: int) -> list[list[Any]]:
    return [route(r) for r in t if r.net.version == v]


def gold(key: str) -> dict[str, Any]:
    return TODAY["calls"][key]


def gold_rows(key: str) -> list[list[Any]]:
    return gold(key)["result"]["routes"]


# Changed on 2026-12-14 by DESIGN.md 91.10 1c-1, 1c-3: routes(d) on junos holds the rows of inet6.0 after the IPv4
# ones, and they print as today's Junos rows, never as a receive row. Written by hand: the golden is never made again.
JUNOS_INET6 = [["fe80::be24:11ff:fef8:f970/128", "Local", None, "fxp0.0", 0, 0,
                "Local fe80::be24:11ff:fef8:f970/128 is directly connected, fxp0.0"],
               ["ff02::2/128", "INET6", None, "", 0, 0, "INET6 ff02::2/128 has no next hop"]]


def unmask(value: Any, folder: Path) -> Any:
    """The golden text with <ANSWERS> and the / of its paths written for this run."""
    if isinstance(value, str):
        return re.sub(r"<ANSWERS>([^ '\"]*)", lambda m: str(folder) + m[1].replace("/", os.sep), value)
    if isinstance(value, list):
        return [unmask(v, folder) for v in value]
    if isinstance(value, dict):
        return {k: unmask(v, folder) for k, v in value.items()}
    return value


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def commands() -> list[str]:
    return [e.command for e in device.record()]


def warnings_of(err: str) -> list[str]:
    return [x for x in err.splitlines() if x.startswith("warning:")]


def raises(exc: type[BaseException], fn: Callable[[], Any]) -> BaseException:
    try:
        got = fn()
    except exc as e:
        return e
    pytest.fail(f"expected {exc.__name__}, the call returned {got!r}")


def m19(fn: Callable[[], Any]) -> str:
    """D30: M19 is a ValueError (and not a VrfError)."""
    e = raises(ValueError, fn)
    assert type(e).__name__ != "VrfError"
    return str(e)


def outcome(fn: Callable[[], Any]) -> list[Any]:
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return [type(e).__name__, str(e)]
    return ["returned"]


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "answers"
    folder.mkdir()
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-13T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def read(folder: Path, text6: str | None, d: Device = R1, vrf: str | None = None, text4: str | None = None) -> Any:
    """Save the IPv4 answer (the lab's, or text4) and the IPv6 one (none when text6 is None), then routes()."""
    if vrf is None:
        put(folder, d.name, V4, IOS4 if text4 is None else text4)
        if text6 is not None:
            put(folder, d.name, V6, text6)
        return routes(d)
    put(folder, d.name, v4vrf(vrf), ipv4_vrf(vrf) if text4 is None else text4)
    if text6 is not None:
        put(folder, d.name, v6vrf(vrf), text6)
    return routes(d, vrf=vrf)


def not_read(folder: Path, err: str, t: Any, reason: str, d: Device = R1, vrf: str | None = None) -> None:
    """Section 11, "not read": IPv4 rows as 0.3.0, families (4,), ipv6_unread word for word, M33 once,
    lookup(IPv6) M19 quoting it. PF10, PF11, PF12, PF13, PF14."""
    key = ("R1 global" if d is R1 else "R2 global") if vrf is None else "R1 vrf BLUE"
    rows4 = gold_rows(key)
    assert fam(t, 4) == rows4
    assert fam(t, 6) == []
    assert len(t) == len(rows4)
    assert t.families == (4,)
    assert t.ipv6_unread == reason
    assert warnings_of(err) == [m33(d, reason, vrf)]
    text = m19(lambda: t.lookup(A6))
    if vrf is None:
        assert text == m19_device(d, reason, f"lookup({A6})")
    else:
        assert reason in text  # READING 5: the device form; whether it names the vrf is not written
    assert t.lookup(IP(rows4[0][0].split("/")[0])) is not None  # the IPv4 part answers as before


def via_rows(t: Any) -> list[list[Any]]:
    return fam(t, 6)


def row6(proto: str, net: str, d: int, m: int, hop: str | None, iface: str, kind: str) -> list[Any]:
    """An IPv6 row as section 5 says: kind via (V6a, V6b), conn (V6c), recv (V6d)."""
    n = str(Net(net))
    h = None if hop is None else str(IP(hop))
    if kind == "recv":
        s = f"{proto} {n} receives the traffic itself, {iface}"
    elif iface.lower() == "null0":
        s = f"{proto} {n} discards the traffic, {iface}"
    elif h is None:
        s = f"{proto} {n} is directly connected, {iface}"
    else:
        s = f"{proto} {n} via {h}" + (f", {iface}" if iface else "")
    return [n, proto, h, iface, d, m, s]


# ==================================================================================================
# STAYS: what 0.3.0 did, kept by 1b (section 10 "Unchanged", 1b-2, 1b-6, 1b-7, G4, F-A7)
# ==================================================================================================

@pytest.mark.parametrize("d, key", [(R1, "R1 global"), (R2, "R2 global")], ids=["iosxe", "ios"])
@pytest.mark.parametrize("with6", [False, True], ids=["no-ipv6-file", "lab-ipv6-file"])
def test_stays_ipv4_rows_first_and_unchanged(replay: Path, d: Device, key: str, with6: bool) -> None:
    # 1b-1, 1b-2: the IPv4 rows in the device's order, as 0.3.0, before any IPv6 row (PF9)
    t = read(replay, LAB6 if with6 else None, d=d)
    g = gold(key)
    n4 = len(g["result"]["routes"])
    assert [route(r) for r in list(t)[:n4]] == g["result"]["routes"]
    assert fam(t, 4) == g["result"]["routes"]
    assert record()[:1] == unmask(g["record"], replay)


def test_stays_ipv4_rows_of_a_vrf(replay: Path) -> None:
    t = read(replay, LAB6_BLUE, vrf="BLUE")
    assert fam(t, 4) == gold_rows("R1 vrf BLUE")
    assert record()[:1] == gold("R1 vrf BLUE")["record"]


@pytest.mark.parametrize("key, setup", [
    ("R1 X66", {V4: IOS4 + "this is not a route line\n"}),
    ("R1 X67", {V4: IOS4 + "B        198.51.100.0/24 [20/0] via 2001:DB8::1, 1d00h\n"}),
    ("R1 no ipv4 file", {}),
], ids=["X66-M1", "X67-M2", "PF19-missing-ipv4-file"])
def test_stays_X66_X67_PF19_ipv4_failure_fails_the_call_and_sends_nothing_ipv6(
        replay: Path, capsys: pytest.CaptureFixture[str], key: str, setup: dict[str, str]) -> None:
    # 1b-2: when the IPv4 answer fails, the call fails as 0.3.0 and nothing IPv6 is sent (PF16, PF19)
    for c, text in setup.items():
        put(replay, "R1", c, text)
    put(replay, "R1", V6, FA1)
    g = unmask(gold(key), replay)
    assert outcome(lambda: routes(R1)) == g["error"]
    assert record() == g["record"]
    assert capsys.readouterr().err == g["err"]


def test_stays_X31_unknown_vrf_is_the_vrf_error_and_nothing_ipv6_is_sent(
        replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X31, 1b-6, D36: VrfError before anything IPv6; the V15 line in the IPv6 file proves nothing (PF16, PF17)
    put(replay, "R1", v4vrf("NOSUCH"), "% IP routing table vrf NOSUCH does not exist\n")
    p6 = put(replay, "R1", v6vrf("NOSUCH"), "% IPv6 routing table NOSUCH does not exist\n")
    g = unmask(gold("R1 vrf NOSUCH"), replay)
    # changed 2026-12-15 (DESIGN.md 91.16, 1f-2, M38, M34; the X31 note): after this IPv4 sentence the IPv6 proof
    # is sent and proves nothing; the words change by hand here, the golden is not made again
    old = "vrfs(d) lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive."
    assert g["error"][1].count(old) == 1
    words = (g["error"][1].replace(old, "vrfs(d) lists the vrfs of a device that have an IPv4 or an IPv6 table; a vrf "
                                        "name is case-sensitive.")
             + " Nor does the answer to 'show ipv6 route vrf NOSUCH' prove an IPv6 table of the vrf 'NOSUCH': it said "
             f"'% IPv6 routing table NOSUCH does not exist'; under --replay it is the saved file {p6}.")
    assert outcome(lambda: routes(R1, vrf="NOSUCH")) == [g["error"][0], words]
    assert record()[:1] == g["record"] and [r[1:3] for r in record()[1:]] == [[v6vrf("NOSUCH"), True]]
    assert capsys.readouterr().err == g["err"]


@pytest.mark.parametrize("key, text", [("table X37", None), ("table lab", LAB6)], ids=["X37", "lab"])
def test_stays_X71_output_table_on_show_ipv6_route(replay: Path, key: str, text: str | None) -> None:
    # 1b-7, X71: Output.table() called by a program keeps the layout's values (PF56)
    put(replay, "R1", V6, X37_V6 if text is None else text)
    with ssh(R1) as s:
        out = s.show(V6)
    assert [{c: r[c] for c in r.columns} for r in out.table()] == gold(key)["result"]


def test_stays_X73_snapshot_sends_nothing_ipv6_and_keeps_its_rows(
        replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1b-5: the snapshot is IPv4 only in this half; its rows and record as 0.3.0, no M33 (PF14)
    shutil.rmtree(replay)
    shutil.copytree(VRF_GOLDEN, replay)
    put(replay, "R1", V6, FA1)
    g = gold("snapshot R1")
    t = routes(snapshot(R1))
    assert fam(t, 4) == g["result"][0]["routes"] and fam(t, 6) == []
    # changed 2026-12-14 (DESIGN.md 91.10 1f-5, 1f-6, X185): the snapshot sends show ipv6 route after the 0.3.0
    # commands; the folder has no file for the IPv6 interface list (U8a), so no IPv6 value is kept and one M35 line
    u8a = (f"there is no saved answer for 'show ipv6 interface brief' under --replay (the file needed is "
           f"{replay / 'R1' / 'show_ipv6_interface_brief.txt'}; save the answers again with --save-replay to see the "
           "IPv6 addresses)")
    assert record() == g["record"] + [["R1", V6, True, ""]]
    assert capsys.readouterr().err == (g["err"] + f"warning: R1: snapshot(): the IPv6 part was not read: {u8a}. The "
                                       "snapshot holds the IPv4 part only.\n")


def test_stays_PF79_junos_rows_keep_their_text(replay: Path) -> None:
    # section 5, the receive row: Junos nh-type values keep today's text (PF79)
    shutil.rmtree(replay)
    shutil.copytree(VRF_GOLDEN, replay)
    assert [route(r) for r in routes(SW1)] == gold_rows("junos sw1") + JUNOS_INET6


def test_stays_ipv4_local_and_null0_rows_keep_their_text(replay: Path) -> None:
    # section 5: IPv4 rows do not change; an IPv4 L route stays "is directly connected" (PF34 on IPv4)
    t = read(replay, FA1)
    strs = [r[6] for r in fam(t, 4)]
    assert "L 192.0.2.1/32 is directly connected, Ethernet0/1" in strs
    assert "S 203.0.113.48/28 discards the traffic, Null0" in strs
    assert strs == [r[6] for r in gold_rows("R1 global")]


def test_stays_X68_hand_table_answers_as_0_3_0() -> None:
    # X68, 1b-3, 1b-4, section 10 item 4: a table built by hand answers an IPv6 lookup as 0.3.0 (PF22)
    t = RouteTable([Route(Net("192.0.2.0/24"), "C", None, "Gi0/0"), Route(Net("2001:db8:9::/48"), "S", IP("2001:db8::9"))])
    assert t.lookup(A6) is None and t.lookup_all(A6) == []
    assert str(t.lookup(IP("2001:db8:9::1"))) == "S 2001:db8:9::/48 via 2001:db8::9"
    assert len(t) == 2 and repr(t) == "RouteTable(2 routes)" and [str(r) for r in t.routes] == [str(r) for r in t]


def test_stays_X70_table_pickled_by_0_3_0_answers_as_0_3_0() -> None:
    # X70: a RouteTable pickled with HEAD's class loads and answers as 0.3.0 (PF36)
    p = TODAY["pickle"]
    t = pickle.loads(base64.b64decode(p["base64"]))
    assert str(t.lookup(IP("2001:db8:1::5"))) == p["lookup 2001:db8:1::5"]
    assert repr(t.lookup(IP("2001:db8:9::5"))) == p["lookup 2001:db8:9::5"]
    assert [str(r) for r in t.lookup_all(IP("2001:db8:2::5"))] == p["lookup_all 2001:db8:2::5"]
    assert str(t.lookup(IP("192.0.2.7"))) == p["lookup 192.0.2.7"]
    assert repr(t) == p["repr"] and len(t) == p["len"]


# ==================================================================================================
# NEW: the observed forms (X25 to X34, X102)
# ==================================================================================================

@pytest.mark.parametrize("d, key", [(R1, "R1 global"), (R2, "R2 global")], ids=["iosxe", "ios"])
@pytest.mark.parametrize("legend", [LEG17, LEG1606, LEG1609], ids=["X25-17.03", "X26-16.06", "X26-16.09"])
def test_X25_X26_one_table_with_the_receive_row_last(
        replay: Path, capsys: pytest.CaptureFixture[str], d: Device, key: str, legend: list[str]) -> None:
    # PF8 (legend counted: the header says 1), PF9, PF15, PF18, PF34
    t = read(replay, v6(FF, n=1, legend=legend), d=d)
    rows4 = gold_rows(key)
    assert [route(r) for r in t][:len(rows4)] == rows4
    assert [route(r) for r in t][len(rows4):] == [["ff00::/8", "L", None, "Null0", 0, 0, FF_STR]]
    assert str(list(t)[-1]) == FF_STR and repr(list(t)[-1]) == FF_STR
    assert t.families == (4, 6)
    assert t.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    assert record() == [[d.name, V4, True, ""], [d.name, V6, True, ""]]
    assert len(t) == len(rows4) + 1 and repr(t) == f"RouteTable({len(rows4) + 1} routes)"  # 1b-3, D11


def test_X25_the_receive_row_is_still_found_by_its_interface(replay: Path) -> None:
    # section 10 item 5: a program that lists Null0 routes by r.interface still finds it
    t = read(replay, FA1)
    assert [str(r) for r in t if r.interface == "Null0" and r.net.version == 6] == [FF_STR]


def test_X27_lookups_and_the_two_parts(replay: Path) -> None:
    # PF10, PF31
    t = read(replay, FA1)
    assert t.lookup(A6) is None and t.lookup_all(A6) == []
    assert str(t.lookup(IP("ff02::5"))) == FF_STR
    t4, t6 = t.ipv4, t.ipv6
    assert fam(t4, 4) == gold_rows("R1 global") and len(t4) == len(gold_rows("R1 global"))
    assert t4.families == (4,) and t4.ipv6_unread == ""
    assert m19(lambda: t4.lookup(A6)) == m19_part(R1, 4, f"lookup({A6})")
    assert m19(lambda: t6.lookup(A4)) == m19_part(R1, 6, f"lookup({A4})")
    assert t6.families == (6,) and t6.ipv6_unread == ""
    assert [str(r) for r in t6] == [FF_STR]
    assert t4.lookup(IP("192.0.2.5")) is not None


def test_X28_vrf_Mgmt_vrf_both_parts(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, v6(FF, name="Mgmt-vrf"), vrf="Mgmt-vrf")
    assert fam(t, 4) == gold_rows("R1 vrf Mgmt-vrf")
    assert [str(r) for r in t if r.net.version == 6] == [FF_STR]
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert commands() == [v4vrf("Mgmt-vrf"), v6vrf("Mgmt-vrf")]
    assert capsys.readouterr().err == ""


def test_X29_vrf_with_ipv4_only_is_read_with_no_ipv6_row(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # V15, F-A3
    t = read(replay, "% IPv6 routing table BLUE does not exist\n", vrf="BLUE")
    assert fam(t, 4) == gold_rows("R1 vrf BLUE") and fam(t, 6) == []
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert t.lookup(A6) is None
    assert capsys.readouterr().err == ""
    assert commands() == [v4vrf("BLUE"), v6vrf("BLUE")]


def test_X30_V15_line_with_the_name_in_other_letters_is_U7(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF17; READING 6: the second form of U7 also gets the replay ending
    t = read(replay, "% IPv6 routing table blue does not exist\n", vrf="BLUE")
    c = v6vrf("BLUE")
    not_read(replay, capsys.readouterr().err, t, u7b(c, "blue", "BLUE") + rs(replay, "R1", c), vrf="BLUE")


def test_V15_line_with_more_after_it_is_not_V15(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # V15: "the whole answer is the one line"; else no header: U4 (READING 7)
    first = "% IPv6 routing table BLUE does not exist"
    t = read(replay, first + "\n" + "\n".join(FF) + "\n", vrf="BLUE")
    c = v6vrf("BLUE")
    not_read(replay, capsys.readouterr().err, t, u4(c, "BLUE", first) + rs(replay, "R1", c), vrf="BLUE")


def test_PF17_V15_line_in_the_global_answer_is_U4(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # V15 is only for show ipv6 route vrf X
    first = "% IPv6 routing table default does not exist"
    t = read(replay, first + "\n")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", first) + rs(replay, "R1", V6))


def test_X32_zero_entries_and_legend_only(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, v6([], n=0))
    assert fam(t, 6) == [] and t.families == (4, 6) and t.ipv6_unread == ""
    assert t.lookup(A6) is None
    assert capsys.readouterr().err == ""


def test_X33_global_header_naming_a_vrf_is_U7(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF32
    t = read(replay, v6(FF, name="Mgmt-vrf"))
    not_read(replay, capsys.readouterr().err, t, u7(V6, 1, "Mgmt-vrf", "default") + rs(replay, "R1", V6))


def test_V3_vrf_header_naming_another_vrf_is_U7(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, v6(FF, name="blue"), vrf="BLUE")
    c = v6vrf("BLUE")
    not_read(replay, capsys.readouterr().err, t, u7(c, 1, "blue", "BLUE") + rs(replay, "R1", c), vrf="BLUE")


def test_X34_load_time_source_and_a_log_line_in_the_legend(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # V2, V7 (PF48: the log line is taken out before the reader)
    text = ("Load for five secs: 1%/0%; one minute: 1%; five minutes: 1%\n"
            "Time source is NTP, 09:00:00.000 UTC Sun Dec 13 2026\n\n"
            + "\n".join([HDR.format(name="default", n=1), LEG17[0], LEG17[1], LOG_IOS, LEG17[2], LEG17[3], *FF]) + "\n")
    t = read(replay, text)
    assert [str(r) for r in t if r.net.version == 6] == [FF_STR]
    assert t.families == (4, 6)
    assert warnings_of(capsys.readouterr().err) == [m9(R1, V6, n_of(text, LOG_IOS), LOG_IOS)]


def _lab_rows() -> list[list[Any]]:
    a = "Ethernet0/1"
    b = "Ethernet0/2"
    ll = "FE80::A8BB:CCFF:FE00:210"
    return [
        row6("S", "::/0", 1, 0, "2001:DB8:0:A::2", "", "via"),
        row6("C", "2001:DB8:0:A::/64", 0, 0, None, a, "conn"),
        row6("L", "2001:DB8:0:A::1/128", 0, 0, None, a, "recv"),
        row6("C", "2001:DB8:0:B::/64", 0, 0, None, b, "conn"),
        row6("L", "2001:DB8:0:B::1/128", 0, 0, None, b, "recv"),
        row6("OI", "2001:DB8:0:F2::1/128", 110, 10, "FE80::2", b, "via"),
        row6("OI", "2001:DB8:0:F2::1/128", 110, 10, ll, a, "via"),
        row6("LC", "2001:DB8:0:FE::1/128", 0, 0, None, "Loopback0", "recv"),
        row6("LC", "2001:DB8:0:FF::1/128", 0, 0, None, "Loopback0", "recv"),
        row6("O", "2001:DB8:0:FF::2/128", 110, 10, "FE80::2", b, "via"),
        row6("O", "2001:DB8:0:FF::2/128", 110, 10, ll, a, "via"),
        row6("C", "2001:DB8:0:100::/64", 0, 0, None, "Ethernet0/3", "conn"),
        row6("L", "2001:DB8:0:100:A8BB:CCFF:FE00:130/128", 0, 0, None, "Ethernet0/3", "recv"),
        row6("OE1", "2001:DB8:E1::/64", 110, 30, "FE80::2", b, "via"),
        row6("OE1", "2001:DB8:E1::/64", 110, 30, ll, a, "via"),
        row6("OE2", "2001:DB8:EE::/48", 110, 20, "FE80::2", b, "via"),
        row6("OE2", "2001:DB8:EE::/48", 110, 20, ll, a, "via"),
        row6("S", "2001:DB8:F1::/48", 1, 0, "2001:DB8:0:A::2", "", "via"),
        row6("S", "2001:DB8:F2::/48", 1, 0, None, a, "conn"),
        row6("S", "2001:DB8:F3::/48", 1, 0, "FE80::2", b, "via"),
        row6("S", "2001:DB8:F4::/48", 1, 0, "2001:DB8:0:A::2", "", "via"),
        row6("S", "2001:DB8:F4::/48", 1, 0, "2001:DB8:0:B::2", "", "via"),
        row6("S", "2001:DB8:F6::/48", 1, 0, None, "Null0", "conn"),
        row6("S", "2001:DB8:F7::/48", 1, 0, None, "Null0", "conn"),
        row6("S", "2001:DB8:DEAD::/48", 1, 0, None, "Null0", "conn"),
        row6("L", "FF00::/8", 0, 0, None, "Null0", "recv"),
    ]


def test_X102_the_lab_global_table_read_whole(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X102 (91.4 T1): 21 route lines, 26 via lines, the tag line among them; codes LC, OE1, OE2 (D8)
    t = read(replay, LAB6)
    assert fam(t, 4) == gold_rows("R1 global")
    assert fam(t, 6) == _lab_rows()
    assert len(fam(t, 6)) == 26
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    assert str(t.lookup(IP("2001:db8:ffff::1"))) == "S ::/0 via 2001:db8:0:a::2"  # X36 on the lab
    assert [str(r) for r in t.lookup_all(IP("2001:db8:f4::9"))] == [
        "S 2001:db8:f4::/48 via 2001:db8:0:a::2", "S 2001:db8:f4::/48 via 2001:db8:0:b::2"]


def test_X102_the_lab_vrf_table_read_whole(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, LAB6_BLUE, vrf="BLUE", text4=BLUE4)
    sub = "Ethernet0/1.100"
    assert fam(t, 6) == [
        row6("C", "2001:DB8:0:B100::/64", 0, 0, None, sub, "conn"),
        row6("L", "2001:DB8:0:B100::1/128", 0, 0, None, sub, "recv"),
        row6("S", "2001:DB8:B1::/48", 1, 0, "2001:DB8:0:B100::2", "", "via"),
        row6("S", "2001:DB8:B2::/48", 1, 0, None, "Null0", "conn"),
        row6("S", "2001:DB8:B4::/48", 1, 0, "FE80::AAAA:BBBB:CCCC:2", sub, "via"),
        row6("L", "FF00::/8", 0, 0, None, "Null0", "recv"),
    ]
    assert t.families == (4, 6) and capsys.readouterr().err == ""


# === X99 to X101: the tag of 91.4 T1 (PF80) ======================================================

TAG = ["S   2001:DB8:F6::/48 [1/0], tag 77", "     via Null0, directly connected"]


def test_X99_a_tag_is_read_and_not_kept(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, v6(TAG + FF))
    six = list(t.ipv6)
    assert route(six[0]) == ["2001:db8:f6::/48", "S", None, "Null0", 1, 0, "S 2001:db8:f6::/48 discards the traffic, Null0"]
    assert not hasattr(six[0], "tag")
    assert "tag" not in Route.__slots__
    assert capsys.readouterr().err == ""
    # the same as for the line without its tag
    put(replay, "R1", V6, v6(["S   2001:DB8:F6::/48 [1/0]", TAG[1]] + FF))
    assert fam(routes(R1), 6) == fam(t, 6)


def test_X100_a_tag_on_an_OE2_route_with_two_paths(replay: Path) -> None:
    lines = ["OE2 2001:DB8:EE::/48 [110/20], tag 77", "     via FE80::2, Ethernet0/2",
             "     via FE80::A8BB:CCFF:FE00:210, Ethernet0/1"] + FF
    t = read(replay, v6(lines))
    assert fam(t, 6)[:2] == [row6("OE2", "2001:DB8:EE::/48", 110, 20, "FE80::2", "Ethernet0/2", "via"),
                             row6("OE2", "2001:DB8:EE::/48", 110, 20, "FE80::A8BB:CCFF:FE00:210", "Ethernet0/1", "via")]


@pytest.mark.parametrize("tail", [",tag 77", ", tag", ", tag 0x4D", ", Tag 77", ", tag 77, name X", " tag 77"])
def test_X101_another_tail_is_U1(replay: Path, capsys: pytest.CaptureFixture[str], tail: str) -> None:
    # the bad line is last, so that no via line stands under it (READING 9)
    bad = "S   2001:DB8:F6::/48 [1/0]" + tail
    text = v6(FF + [bad], n=2)
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, u1(V6, n_of(text, bad), bad) + rs(replay, "R1", V6))


# ==================================================================================================
# NEW: the maker's forms (X35 to X39, X95, X96: read)
# ==================================================================================================

@pytest.mark.parametrize("lines, rows", [
    pytest.param(["OI  2001:DB8:3::/64 [110/20]", "     via FE80::2, GigabitEthernet0/0",
                  "     via FE80::3, GigabitEthernet0/1"],
                 [row6("OI", "2001:DB8:3::/64", 110, 20, "FE80::2", "GigabitEthernet0/0", "via"),
                  row6("OI", "2001:DB8:3::/64", 110, 20, "FE80::3", "GigabitEthernet0/1", "via")], id="X35"),
    pytest.param(["S   ::/0 [1/0]", "     via 2001:DB8::5"],
                 [row6("S", "::/0", 1, 0, "2001:DB8::5", "", "via")], id="X36"),
    pytest.param(["C   2001:DB8:1::/64 [0/0]", "     via GigabitEthernet0/0.100, directly connected",
                  "O   2001:DB8:2::/64 [110/2]", "     via FE80::2, Port-channel1"],
                 [row6("C", "2001:DB8:1::/64", 0, 0, None, "GigabitEthernet0/0.100", "conn"),
                  row6("O", "2001:DB8:2::/64", 110, 2, "FE80::2", "Port-channel1", "via")], id="X37-PF1-PF5"),
    pytest.param(["C   2001:DB8:4::/64 [0/0]", "     via Serial0/1/0:0, directly connected"],
                 [row6("C", "2001:DB8:4::/64", 0, 0, None, "Serial0/1/0:0", "conn")], id="X38"),
    pytest.param(["O   2001:DB8:3::/64 [110/20]", "     via FE80::2, GigabitEthernet0/0", "",
                  "     via FE80::3, GigabitEthernet0/1"],
                 [row6("O", "2001:DB8:3::/64", 110, 20, "FE80::2", "GigabitEthernet0/0", "via"),
                  row6("O", "2001:DB8:3::/64", 110, 20, "FE80::3", "GigabitEthernet0/1", "via")], id="X39"),
    pytest.param(["S   2001:DB8:8::/48 [1/0]", "     via FE80::1, Tunnel5"],
                 [row6("S", "2001:DB8:8::/48", 1, 0, "FE80::1", "Tunnel5", "via")], id="X95-read"),
    pytest.param(["C   2001:DB8:9::/64 [0/0]", "     via Fa0/0, directly connected"],
                 [row6("C", "2001:DB8:9::/64", 0, 0, None, "Fa0/0", "conn")], id="X96-read"),
    pytest.param(["LC  2001:DB8:A::1/128 [0/0]", "     via Loopback0, receive"],
                 [row6("LC", "2001:DB8:A::1/128", 0, 0, None, "Loopback0", "recv")], id="V6d-loopback"),
])
def test_X35_to_X39_maker_forms_read_whole(replay: Path, capsys: pytest.CaptureFixture[str],
                                           lines: list[str], rows: list[list[Any]]) -> None:
    t = read(replay, v6(lines + FF))
    assert fam(t, 6) == rows + [row6("L", "FF00::/8", 0, 0, None, "Null0", "recv")]
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == ""


def test_X35_X36_lookups_on_the_maker_forms(replay: Path) -> None:
    t = read(replay, v6(["S   ::/0 [1/0]", "     via 2001:DB8::5", "OI  2001:DB8:3::/64 [110/20]",
                         "     via FE80::2, GigabitEthernet0/0", "     via FE80::3, GigabitEthernet0/1"] + FF))
    assert str(t.lookup(IP("2001:db8:ffff::1"))) == "S ::/0 via 2001:db8::5"
    assert [str(r) for r in t.lookup_all(IP("2001:db8:3::9"))] == [
        "OI 2001:db8:3::/64 via fe80::2, GigabitEthernet0/0", "OI 2001:db8:3::/64 via fe80::3, GigabitEthernet0/1"]
    assert str(t.lookup(IP("ff02::1"))) == FF_STR


# ==================================================================================================
# NEW: "not read" (X40 to X60, X94 to X97)
# ==================================================================================================

def test_X40_refused_is_U6_one_stderr_line_record_not_ok(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # V8, G7 (PF30: warn=False, so no "refused" line beside M33); READING 1: no full stop at the end
    t = read(replay, CARET)
    err = capsys.readouterr().err
    reason = f"the device refused '{V6}': " + INVALID.rstrip(".")
    not_read(replay, err, t, reason)
    assert len(err.splitlines()) == 1
    rec = record()
    assert [r[:3] for r in rec] == [["R1", V4, True], ["R1", V6, False]]


def test_X41_no_header_a_route_line_only_is_U4(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, RA + "\n" + VA + "\n")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", RA) + rs(replay, "R1", V6))


def test_X42_empty_answer_is_U4_second_form(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, "")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", None) + rs(replay, "R1", V6))


def test_X43_classic_header_is_U4(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first = "IPv6 Routing Table - 9 entries"
    t = read(replay, "\n".join([first, *LEG17, *FF]) + "\n")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", first) + rs(replay, "R1", V6))


def test_X44_classic_vrf_header_is_U4(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first = "IPv6 Routing Table VRF1 - 6 entries"
    c = v6vrf("VRF1")
    t = read(replay, "\n".join([first, *LEG17, *FF]) + "\n", vrf="VRF1")
    err = capsys.readouterr().err
    reason = u4(c, "VRF1", first) + rs(replay, "R1", c)
    assert fam(t, 4) == gold_rows("R1 vrf VRF1") and fam(t, 6) == []
    assert t.families == (4,) and t.ipv6_unread == reason
    assert warnings_of(err) == [m33(R1, reason, "VRF1")]


def test_X45_X61_unknown_line_between_routes_U1_and_1_more_under_replay(
        replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF2, PF12 (no IPv6 row kept, not even those before the line), T6.1, X61, PF49
    text = v6([RA, VA, UNK, RB, VB, RC, VC, UNK2] + FF)
    t = read(replay, text)
    reason = u1(V6, 8, UNK, 1) + rs(replay, "R1", V6)
    assert reason.endswith(os.sep + "show_ipv6_route.txt")
    not_read(replay, capsys.readouterr().err, t, reason)


def test_X46_route_with_no_via_then_a_route_is_U2(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF3
    t = read(replay, v6([RA, RB, VB] + FF))
    not_read(replay, capsys.readouterr().err, t, u2(V6, 6, RA) + rs(replay, "R1", V6))


def test_X47_route_with_no_via_at_the_end_is_U2(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = v6([RB, VB] + FF + [RA])
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, u2(V6, n_of(text, RA), RA) + rs(replay, "R1", V6))


def test_X48_via_line_right_after_the_legend_is_U3(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF4
    t = read(replay, v6([VA] + FF))
    not_read(replay, capsys.readouterr().err, t, u3(V6, 6, VA) + rs(replay, "R1", V6))


def test_X49_legend_line_after_a_route_is_U1(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    leg = "       OE1 - OSPF ext 1, OE2 - OSPF ext 2, ON1 - OSPF NSSA ext 1"
    t = read(replay, v6([RA, VA, leg] + FF))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, leg) + rs(replay, "R1", V6))


BAD_VIAS = [
    ("X50", "     via ::, FastEthernet0/0"),
    ("X51-no-tail", "     via ::FFFF:192.0.2.9"),
    ("X51-tail", "     via ::FFFF:192.0.2.9, indirectly connected"),
    ("X52-alone-PF6", "     via 2001:DB8::2%default"),
    ("X52-tail-PF6", "     via 2001:DB8::2%default, indirectly connected"),
    ("X53", "     via 2001:DB8::1, receive"),
    ("X54-multicast", "     via FF02::1"),
    ("X54-loopback", "     via ::1"),
    ("X55-Null", "     via 2001:DB8:1::1, Null"),
    ("X55-Shortcut", "     via 2001:DB8::1, Tunnel1 [Shortcut]"),
    ("X55-comma", "     via 2001:DB8::1,"),
    ("X94-dotted-PF72", "     via ::192.0.2.9"),
    ("X94-compatible-PF72", "     via ::C000:209"),
    ("X94-mapped-tunnel-PF27", "     via ::ffff:192.0.2.9, Tunnel1"),
    ("X95-link-local-alone-PF73", "     via FE80::1"),
    ("X96-hex-word-PF74", "     via 2001:DB8::1, fe80"),
    ("PF26-zone", "     via FE80::1%GigabitEthernet0/0, GigabitEthernet0/0"),
    ("PF27-mapped-hex", "     via ::ffff:c000:209"),
    ("PF28-unspecified", "     via ::"),
    ("PF28-multicast-with-if", "     via FF02::1, GigabitEthernet0/0"),
    ("PF29-digit-first", "     via 2001:DB8::1, 0/0"),
    ("PF29-no-digit", "     via 2001:DB8::1, Tunnel"),
    ("PF29-address-as-if", "     via 2001:DB8::1, fe80::1"),
    ("PF29-space", "     via 2001:DB8::1, Gi 0/0"),
    ("PF29-receive-as-if", "     via receive, directly connected"),
    ("V6-ipv4-next-hop", "     via 192.0.2.9"),
    ("V6-c-with-address", "     via 2001:DB8::1, directly connected"),
]


@pytest.mark.parametrize("bad", [b for _, b in BAD_VIAS], ids=[i for i, _ in BAD_VIAS])
def test_X50_to_X55_X94_to_X96_next_hops_that_are_not_read_are_U1(
        replay: Path, capsys: pytest.CaptureFixture[str], bad: str) -> None:
    # the bad via line is the second path of a route, so the route has a via line (READING 9)
    t = read(replay, v6([RA, VA, bad] + FF))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, bad) + rs(replay, "R1", V6))


@pytest.mark.parametrize("bad", ["B  %2001:DB8:E::/48 [20/0]", "S   192.0.2.0/24 [1/0]", "S   2001:DB8::1/48 [1/0]",
                                 "S   2001:DB8:5::/48 [1/0] via 2001:DB8::5", "S   2001:DB8:5::/129 [1/0]"],
                         ids=["X56-flag", "X56-ipv4", "X56-not-a-subnet", "V5-via-on-the-line", "V5-length"])
def test_X56_route_lines_that_are_not_read_are_U1(replay: Path, capsys: pytest.CaptureFixture[str], bad: str) -> None:
    text = v6(FF + [bad], n=1)
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, u1(V6, n_of(text, bad), bad) + rs(replay, "R1", V6))


def test_X57_header_count_differs_is_U5(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF7, V13, D29
    t = read(replay, v6(FF, n=2))
    not_read(replay, capsys.readouterr().err, t, u5(V6, 2, 1) + rs(replay, "R1", V6))


def test_V13_counts_route_lines_not_paths(replay: Path) -> None:
    # 91.4 T1: 14 entries over 16 paths was seen; a route of two paths counts once
    t = read(replay, v6(["OI  2001:DB8:3::/64 [110/20]", "     via FE80::2, GigabitEthernet0/0",
                         "     via FE80::3, GigabitEthernet0/1"] + FF, n=2))
    assert t.families == (4, 6) and len(fam(t, 6)) == 3


def test_X58_two_headers_is_U1(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # V14
    second = HDR.format(name="default", n=1)
    text = v6(FF + [second])
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, u1(V6, n_of(text, second, 2), second) + rs(replay, "R1", V6))


def test_X59_an_unknown_line_and_a_wrong_count_the_line_wins(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF33
    t = read(replay, v6([RA, VA, UNK] + FF, n=5))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, UNK) + rs(replay, "R1", V6))


def test_X60_no_header_and_an_unknown_line_is_U4(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, "\n".join([UNK, *LEG17, *FF]) + "\n")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", UNK) + rs(replay, "R1", V6))


def test_U2_U3_U1_order_of_the_answer_and_more_counts_every_kind(
        replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # D46: the first failing line in answer order speaks; MORE counts the other failing lines (READING 8)
    text = v6([VB, RA, RC, VC, UNK] + FF)  # U3 line 6, U2 line 7, U1 line 10
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, u3(V6, 6, VB, 2) + rs(replay, "R1", V6))


def test_U1_line_cut_at_120(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    long = "x" * 130 + "   "
    t = read(replay, v6([RA, VA, long] + FF))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, long) + rs(replay, "R1", V6))
    assert "'" + "x" * 120 + "...'" in t.ipv6_unread


# === X97: the cut answers of section 13 =========================================================

def test_X97_cut_between_the_paths_of_a_last_route_reads_as_whole(replay: Path) -> None:
    # the stated limit: another route last, a path cut off
    t = read(replay, v6(FF + ["OI  2001:DB8:3::/64 [110/20]", "     via FE80::2, GigabitEthernet0/0"]))
    assert t.families == (4, 6) and len(fam(t, 6)) == 2


def test_X97_cut_inside_the_last_via_line_reads_a_wrong_value_as_whole(replay: Path) -> None:
    t = read(replay, v6(FF + ["OI  2001:DB8:3::/64 [110/20]", "     via FE80::2, GigabitEthernet0"]))
    assert t.families == (4, 6) and fam(t, 6)[-1][3] == "GigabitEthernet0"


@pytest.mark.parametrize("which", ["U2", "U5", "U1"])
def test_X97_cuts_with_FF00_last_are_not_read(replay: Path, capsys: pytest.CaptureFixture[str], which: str) -> None:
    before = [RA, VA]
    if which == "U2":     # cut after the FF00::/8 route line
        text = v6(before + [FF[0]])
        reason = u2(V6, 8, FF[0])
    elif which == "U5":   # cut before the FF00::/8 route line
        text = v6(before, n=2)
        reason = u5(V6, 2, 1)
    else:                 # cut inside the via line of FF00::/8
        text = v6(before + [FF[0], "     via Null0, rec"])
        reason = u1(V6, 9, "     via Null0, rec")
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, reason + rs(replay, "R1", V6))


# === X72: line ends (91.5 R8 for replay files) ===================================================

@pytest.mark.parametrize("end", ["\r\n", "\r"], ids=["CRLF", "lone-CR"])
def test_X72_crlf_and_lone_cr_read_as_whole(replay: Path, capsys: pytest.CaptureFixture[str], end: str) -> None:
    t = read(replay, FA1.replace("\n", end))
    assert [str(r) for r in t if r.net.version == 6] == [FF_STR] and t.families == (4, 6)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("end", ["\r\n", "\r", "\r\r\n"], ids=["CRLF", "lone-CR", "CRCRLF"])
def test_X72_line_numbers_under_replay(replay: Path, capsys: pytest.CaptureFixture[str], end: str) -> None:
    # READING 10: under --replay the answer as received is the text of 91.5 R8 (\r\r\n is one line end)
    plain = v6([RA, VA, UNK] + FF)
    t = read(replay, plain.replace("\n", end))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, UNK) + rs(replay, "R1", V6))


# ==================================================================================================
# NEW: replay folders (G4, 1b-8, X62, PF20)
# ==================================================================================================

def test_X62_a_0_3_0_replay_folder_is_U8_with_no_record_row(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, None)
    err = capsys.readouterr().err
    reason = u8(V6, saved(replay, "R1", V6))
    not_read(replay, err, t, reason)
    assert len(err.splitlines()) == 1
    assert record() == [["R1", V4, True, ""]]


def test_X62_vrf_with_no_ipv6_file(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, None, vrf="BLUE", text4=BLUE4)
    c = v6vrf("BLUE")
    not_read(replay, capsys.readouterr().err, t, u8(c, saved(replay, "R1", c)), vrf="BLUE")
    assert commands() == [v4vrf("BLUE")]


def test_1b_8_a_saved_file_that_cannot_be_read_is_U6(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1b-8: "A file that cannot be read: U6" (here a folder in the place of the file)
    put(replay, "R1", V4, IOS4)
    (replay / "R1" / "show_ipv6_route.txt").mkdir()
    t = routes(R1)
    err = capsys.readouterr().err
    assert t.families == (4,) and fam(t, 4) == gold_rows("R1 global") and fam(t, 6) == []
    assert t.ipv6_unread.startswith(f"reading '{V6}' failed: ")
    assert warnings_of(err) == [m33(R1, t.ipv6_unread)]


# ==================================================================================================
# NEW: a live session that fails on the IPv6 read (G8, X63 to X65, X72 live, X74)
# ==================================================================================================

class FakeConn:
    """A netmiko connection that answers from a table. Nothing leaves the machine."""
    answers: dict[str, Any] = {}
    sent: list[str] = []
    close_error: Exception | None = None

    def __init__(self, **kw: Any) -> None:
        pass

    def enable(self) -> None:
        pass

    def send_command(self, command: str, **kw: Any) -> str:
        FakeConn.sent.append(command)
        a = FakeConn.answers.get(command, f"output of {command}\n")
        if isinstance(a, BaseException):
            raise a
        return a

    def read_channel(self) -> str:
        return ""

    def disconnect(self) -> None:
        if FakeConn.close_error is not None:
            raise FakeConn.close_error


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-13T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_ASKED", {})
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.bogo")])
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeConn)
    monkeypatch.setattr(FakeConn, "answers", {})
    monkeypatch.setattr(FakeConn, "sent", [])
    monkeypatch.setattr(FakeConn, "close_error", None)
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


def test_live_sends_ipv4_then_ipv6_in_one_session(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1b-1, G8, PF15
    FakeConn.answers = {V4: IOS4, V6: FA1}
    t = routes(R1)
    assert [c for c in FakeConn.sent if c.startswith("show ip")] == [V4, V6]
    assert t.families == (4, 6) and fam(t, 4) == gold_rows("R1 global")
    assert capsys.readouterr().err == ""


def test_X45_live_has_no_replay_ending(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    FakeConn.answers = {V4: IOS4, V6: v6([RA, VA, UNK, RB, VB, RC, VC, UNK2] + FF)}
    t = routes(R1)
    not_read(live, capsys.readouterr().err, t, u1(V6, 8, UNK, 1))


def test_X63_time_out_on_the_ipv6_read_is_U6(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    FakeConn.answers = {V4: IOS4, V6: ReadTimeout("Pattern not detected")}
    t = routes(R1)
    reason = t.ipv6_unread
    # READING 2: TYPE is the type the session gives (section 13: a ReadTimeout becomes TimeoutError)
    assert reason.startswith(f"reading '{V6}' failed: TimeoutError: ") and not reason.endswith(".")
    not_read(live, capsys.readouterr().err, t, reason)


def test_G8_another_exception_on_the_ipv6_read_is_U6(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    FakeConn.answers = {V4: IOS4, V6: OSError("Socket is closed")}
    t = routes(R1)
    assert t.ipv6_unread.startswith(f"reading '{V6}' failed: ") and "Socket is closed" in t.ipv6_unread
    not_read(live, capsys.readouterr().err, t, t.ipv6_unread)


def test_X64_close_raising_after_U6_keeps_the_table(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF35; READING 11: how the close error is added is not written; it must be in the reason
    FakeConn.answers = {V4: IOS4, V6: ReadTimeout("Pattern not detected")}
    FakeConn.close_error = OSError("the close went wrong")
    t = routes(R1)
    assert t.ipv6_unread.startswith(f"reading '{V6}' failed: TimeoutError: ")
    assert "the close went wrong" in t.ipv6_unread
    not_read(live, capsys.readouterr().err, t, t.ipv6_unread)


def test_X65_ctrl_c_during_the_ipv6_read_goes_through(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF21
    FakeConn.answers = {V4: IOS4, V6: KeyboardInterrupt()}
    with pytest.raises(KeyboardInterrupt):
        routes(R1)
    assert V6 in FakeConn.sent  # the IPv6 read was made, so the test proves the pass-through


def test_X72_live_cr_cr_lf_is_one_line_end_as_under_replay(live: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X72, ruling B3 of 2026-12-13 (DESIGN.md 91.7): the reader cuts lines through device._one_end, so
    # \r\r\n is one line end live too and N is the same as under --replay (READING 10 corrected)
    text = v6([RA, VA], n=2).replace(VA + "\n", VA + "\r\r\n") + UNK + "\n" + "\n".join(FF) + "\n"
    FakeConn.answers = {V4: IOS4, V6: text}
    t = routes(R1)
    n = text.replace("\r\r\n", "\n").splitlines().index(UNK) + 1
    assert n == 8
    not_read(live, capsys.readouterr().err, t, u1(V6, n, UNK))


def _vrf_warning(path: Path, name: str, other: str) -> str:
    return (f"warning: the saved answer {path} of the vrf '{name}' replaces the one of the vrf '{other}' written "
            f"in this run: two vrf names share one saved file when they differ only by case or by signs other "
            f"than a to z and 0 to 9. Under --replay the vrf '{other}' will then be refused.")


def test_X74_two_vrf_names_sharing_a_saved_file_warn_for_the_ipv6_read_too(
        live: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # 1b-6; READING 12: the warning of snapshot._saved is printed under --save-replay (no file is
    # written under --replay)
    save = live / "saved"
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(save))
    FakeConn.answers = {v4vrf("A"): ipv4_vrf("A"), v4vrf("a"): ipv4_vrf("a"),
                        v6vrf("A"): v6(FF, name="A"), v6vrf("a"): v6(FF, name="a")}
    routes(R1, vrf="A")
    assert [w for w in warnings_of(capsys.readouterr().err) if "saved answer" in w] == []
    t = routes(R1, vrf="a")
    assert t.families == (4, 6)
    assert [w for w in warnings_of(capsys.readouterr().err) if "saved answer" in w] == [
        _vrf_warning(save / "R1" / "show_ip_route_vrf_a.txt", "a", "A"),
        _vrf_warning(save / "R1" / "show_ipv6_route_vrf_a.txt", "a", "A")]


# ==================================================================================================
# NEW: RouteTable (1b-3, 1b-4, X68 to X70, X98, X73)
# ==================================================================================================

H4 = [Route(Net("192.0.2.0/24"), "C", None, "Gi0/0"), Route(Net("198.51.100.0/24"), "S", IP("192.0.2.9"))]
H6 = [Route(Net("2001:db8:9::/48"), "S", IP("2001:db8::9")), Route(Net("2001:db8:a::/48"), "S", None, "Null0")]


def test_1b_3_class_defaults_and_keyword_only_arguments() -> None:
    # PF36
    assert RouteTable.families is None and RouteTable.ipv6_unread == ""
    with pytest.raises(TypeError):
        RouteTable(H4, (4,), "x")  # type: ignore[misc]


def test_X68_hand_table_families_none_and_parts_filter() -> None:
    # PF22
    t = RouteTable(H4 + H6)
    assert t.families is None and t.ipv6_unread == ""
    assert t.lookup(A6) is None
    assert [str(r) for r in t.ipv4] == [str(r) for r in H4] and t.ipv4.families is None
    assert [str(r) for r in t.ipv6] == [str(r) for r in H6] and t.ipv6.families is None
    assert t.ipv6.lookup(A4) is None and t.ipv4.lookup(A6) is None  # "keep None": they answer as 0.3.0


def test_1b_3_parts_are_read_only_built_once_and_chained(replay: Path) -> None:
    # D27, X98: t.ipv4.ipv4 is t.ipv4
    t = read(replay, FA1)
    assert t.ipv4 is t.ipv4 and t.ipv6 is t.ipv6
    assert t.ipv4.ipv4 is t.ipv4 and t.ipv6.ipv6 is t.ipv6
    with pytest.raises(AttributeError):
        t.ipv4 = t  # type: ignore[misc]
    assert len(t) == len(t.routes) == len(t.ipv4) + len(t.ipv6)


def test_X70_pickled_by_0_3_0_has_the_new_defaults() -> None:
    # PF36: class defaults, so a 0.3.0 table answers as 0.3.0
    t = pickle.loads(base64.b64decode(TODAY["pickle"]["base64"]))
    assert t.families is None and t.ipv6_unread == ""
    assert t.lookup(IP("2001:db8:9::5")) is None
    assert [str(r) for r in t.ipv6] == ["S 2001:db8:1::/48 via 2001:db8::2", "S 2001:db8:2::/48 discards the traffic, Null0"]
    assert [str(r) for r in t.ipv4] == ["C 192.0.2.0/24 is directly connected, GigabitEthernet0/0"]


def test_X98_device_table_not_read_lookup_lookup_all_and_ipv6(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, None)
    reason = u8(V6, saved(replay, "R1", V6))
    assert m19(lambda: t.lookup(A6)) == m19_device(R1, reason, f"lookup({A6})")
    assert m19(lambda: t.lookup_all(A6)) == m19_device(R1, reason, f"lookup_all({A6})")
    assert m19(lambda: t.ipv6) == m19_device(R1, reason, "ipv6")
    # t.ipv4 of it: (4,), no reason, the t.ipv4 form (G2, PF25)
    assert t.ipv4.ipv6_unread == "" and t.ipv4.families == (4,)
    assert m19(lambda: t.ipv4.lookup(A6)) == m19_part(R1, 4, f"lookup({A6})")
    assert m19(lambda: t.ipv4.lookup_all(A6)) == m19_part(R1, 4, f"lookup_all({A6})")


def test_X98_chained_parts_raise_in_their_forms(replay: Path) -> None:
    # READING 14: the words of M19 for the property (not a lookup) on a part are not written: the first sentence
    t = read(replay, FA1)
    assert m19(lambda: t.ipv4.ipv6).startswith(f"This table holds the IPv4 routes of {R1.name} only (t.ipv4).")
    assert m19(lambda: t.ipv6.ipv4).startswith(f"This table holds the IPv6 routes of {R1.name} only (t.ipv6).")


def test_X98_hand_tables_with_families() -> None:
    # M19 hand form; M19h; PF76; families by hand must be None, (4,), (6,) or (4, 6)
    t6 = RouteTable(H6, families=(6,))
    assert m19(lambda: t6.lookup(A4)) == m19_hand("(6,)", f"lookup({A4})", 4)
    assert str(t6.lookup(IP("2001:db8:9::1"))) == "S 2001:db8:9::/48 via 2001:db8::9"
    t4 = RouteTable(H4, families=(4,), ipv6_unread="IPv4 routes only")
    assert t4.ipv6_unread == "IPv4 routes only"
    assert m19(lambda: t4.lookup(A6)) == m19_hand("(4,)", f"lookup({A6})", 6, "IPv4 routes only")
    assert m19(lambda: RouteTable(H4, families=(4,))) == M19H
    assert m19(lambda: RouteTable(H4, families=(4,), ipv6_unread="")) == M19H
    for bad in [(5,), (6, 4), (4, 4), (), [4, 6]]:  # READING 15: a list is not a tuple
        e = raises(ValueError, lambda: RouteTable(H4, families=bad))  # type: ignore[arg-type]
        assert repr(bad) in str(e) or str(bad) in str(e)


def test_PF25_m19_is_decided_by_families_alone() -> None:
    t = RouteTable(H4 + H6, families=(4, 6), ipv6_unread="a note")
    assert str(t.lookup(IP("2001:db8:9::1"))) == "S 2001:db8:9::/48 via 2001:db8::9"
    assert t.lookup(A6) is None


def test_1b_4_and_X69_a_table_built_from_a_read_table(replay: Path) -> None:
    t = read(replay, None)
    plain = RouteTable([r for r in t if r.protocol != "S"])
    assert plain.families is None and plain.lookup(A6) is None  # as 0.3.0
    kept = RouteTable([r for r in t if r.protocol != "S"], families=t.families, ipv6_unread=t.ipv6_unread)
    assert m19(lambda: kept.lookup(A6)) == m19_hand("(4,)", f"lookup({A6})", 6, t.ipv6_unread)  # X69
    assert m19(lambda: RouteTable(list(t.ipv4), families=t.ipv4.families, ipv6_unread=t.ipv4.ipv6_unread)) == M19H
    own = RouteTable(list(t.ipv4), families=(4,), ipv6_unread="IPv4 routes only")
    assert m19(lambda: own.lookup(A6)) == m19_hand("(4,)", f"lookup({A6})", 6, "IPv4 routes only")


def test_PF75_two_tables_of_families_4_say_different_words(replay: Path) -> None:
    t = read(replay, None)
    assert t.families == t.ipv4.families == (4,)
    assert m19(lambda: t.lookup(A6)) != m19(lambda: t.ipv4.lookup(A6))


def test_X73_routes_of_a_snapshot(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1b-5, PF24: families (4,), U10, no M33; M19 in the snapshot form
    shutil.rmtree(replay)
    shutil.copytree(VRF_GOLDEN, replay)
    # changed 2026-12-14 (DESIGN.md 91.10 1f-5, 1f-10, X167): U10 is no longer given; this 0.3.0 folder has no IPv6
    # file, so the snapshot's IPv6 part is not read (U8), one M35 line says so, and routes(s) takes that reason
    u10 = (f"there is no saved answer for '{V6}' under --replay (the file needed is {replay / 'R1' / 'show_ipv6_route.txt'}; "
           "save the answers again with --save-replay to see the IPv6 routes)")
    m35 = [f"warning: R1: snapshot(): the IPv6 part was not read: {u10}. The snapshot holds the IPv4 part only."]
    t = routes(snapshot(R1))
    assert t.families == (4,) and t.ipv6_unread == u10
    assert warnings_of(capsys.readouterr().err) == m35
    assert m19(lambda: t.lookup(A6)) == m19_snapshot(R1, u10, f"lookup({A6})")
    assert m19(lambda: t.lookup_all(A6)) == m19_snapshot(R1, u10, f"lookup_all({A6})")
    assert m19(lambda: t.ipv6) == m19_snapshot(R1, u10, "ipv6")
    tb = routes(snapshot(R1, vrfs=["BLUE"]), vrf="BLUE")
    assert fam(tb, 4) == gold("snapshot R1 BLUE")["result"][0]["routes"]
    assert tb.families == (4,) and tb.ipv6_unread == u10
    assert warnings_of(capsys.readouterr().err) == m35


# ==================================================================================================
# Added on 2026-12-13 under the rulings B5 to B11 of DESIGN.md 91.7 (after the code review of step 1b).
# Each test names its ruling. The tests above are unchanged.
# ==================================================================================================

def test_B5_a_route_line_whose_prefix_fails_leaves_its_via_line_U3(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = "S   2001:DB8::1/48 [1/0]"  # V5's pattern, not a subnet: U1; the via line under it is U3, counted in MORE
    t = read(replay, v6([RA, VA, bad, VB] + FF, n=3))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, bad, 1) + rs(replay, "R1", V6))


def test_B6_blank_lines_only_is_U4_empty(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, "\n   \n\t\n\n")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", None) + rs(replay, "R1", V6))


def test_B7_a_log_line_then_the_refusal_is_U6_with_M9(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, LOG_IOS + "\n" + CARET)
    reason = f"the device refused '{V6}': " + INVALID.rstrip(".")
    err = capsys.readouterr().err
    assert warnings_of(err) == [m9(R1, V6, 1, LOG_IOS), m33(R1, reason)]
    assert t.families == (4,) and t.ipv6_unread == reason and fam(t, 6) == []
    assert m19(lambda: t.lookup(A6)) == m19_device(R1, reason, f"lookup({A6})")


@pytest.mark.parametrize("bad", [
    pytest.param("     via 2001:DB8::6 , GigabitEthernet0/0", id="B8-space-before-the-comma"),
    pytest.param("     via 2001:DB8::6,GigabitEthernet0/0", id="B8-no-space-after-the-comma"),
    pytest.param("     via 2001:DB8::6,  GigabitEthernet0/0", id="B8-two-spaces-after-the-comma"),
    pytest.param("     via 2001:DB8::6, FF02::1", id="B9-multicast-address-as-IF"),
    pytest.param("     via 2001:DB8::6, 2001:DB8::7", id="B9-address-as-IF"),
    pytest.param("     via FE80::1%Vlan1, directly connected", id="B9-zone-as-IF"),
    pytest.param("     via 2001:DB8::6, Vlan1%2", id="B9-percent-in-IF"),
    pytest.param("     via 2001:DB8::6,\u00a0GigabitEthernet0/0", id="B10-no-break-space-after-the-comma"),
    pytest.param("     via\u00a02001:DB8::6", id="B10-no-break-space-after-via"),
    pytest.param("     via 2001:DB8::6, Gi\u0660/\u0660", id="B10-Arabic-Indic-digits-in-IF"),
    pytest.param("     via 2001:DB8::6, Gi0/\u0660", id="B10-an-Arabic-Indic-digit-beside-ASCII-in-IF"),
])
def test_B8_B9_B10_via_texts_that_are_not_read(replay: Path, capsys: pytest.CaptureFixture[str], bad: str) -> None:
    t = read(replay, v6([RA, VA, bad] + FF))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, bad) + rs(replay, "R1", V6))


def test_B9_a_colon_alone_does_not_refuse_the_interface(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = read(replay, v6(["S   2001:DB8:8::/48 [1/0]", "     via FE80::1, Serial0/0/0:0"] + FF))
    assert fam(t, 6) == [row6("S", "2001:DB8:8::/48", 1, 0, "FE80::1", "Serial0/0/0:0", "via"),
                         row6("L", "FF00::/8", 0, 0, None, "Null0", "recv")]
    assert t.families == (4, 6) and capsys.readouterr().err == ""


@pytest.mark.parametrize("bad", [
    pytest.param("S   2001:DB8:5::/48 [\u0661/\u0660]", id="B10-bracket"),
    pytest.param("S   2001:DB8:5::/48 [1/0], tag \u0667\u0667", id="B10-tag"),
    pytest.param("S\u00a0  2001:DB8:5::/48 [1/0]", id="B10-no-break-space"),
    pytest.param("S*  2001:DB8:5::/48 [1/0]", id="B11-code-with-a-flag"),
    pytest.param("Load for five secs: 1%/0%; one minute: 1%; five minutes: 1%", id="B11-V2-after-the-header"),
    pytest.param("Time source is NTP, 09:00:00.000 UTC Sun Dec 13 2026", id="B11-V2-time-after-the-header"),
])
def test_B10_B11_route_area_lines_that_are_not_read(replay: Path, capsys: pytest.CaptureFixture[str], bad: str) -> None:
    text = v6(FF + [bad], n=1)
    t = read(replay, text)
    not_read(replay, capsys.readouterr().err, t, u1(V6, n_of(text, bad), bad) + rs(replay, "R1", V6))


@pytest.mark.parametrize("first", [
    pytest.param("IPv6 Routing Table - default - \u0661 entries", id="B10-count-in-Arabic-Indic-digits"),
    pytest.param("IPv6 Routing Table - default - 1 entries x", id="B11-header-with-an-end"),
])
def test_B10_B11_header_lines_that_are_not_read_are_U4(replay: Path, capsys: pytest.CaptureFixture[str], first: str) -> None:
    t = read(replay, "\n".join([first, *LEG17, *FF]) + "\n")
    not_read(replay, capsys.readouterr().err, t, u4(V6, "default", first) + rs(replay, "R1", V6))


@pytest.mark.parametrize("said", ["% IPv6 routing table BLUE does not exist x", "x % IPv6 routing table BLUE does not exist"],
                         ids=["B11-V15-text-after", "B11-V15-text-before"])
def test_B11_V15_is_the_whole_line(replay: Path, capsys: pytest.CaptureFixture[str], said: str) -> None:
    t = read(replay, said + "\n", vrf="BLUE")
    c = v6vrf("BLUE")
    not_read(replay, capsys.readouterr().err, t, u4(c, "BLUE", said) + rs(replay, "R1", c), vrf="BLUE")


def test_B11_a_junos_Receive_keeps_its_text(replay: Path) -> None:
    # section 5: only the exact word receive of the IPv6 reader makes a receive row; Junos words keep today's text
    shutil.rmtree(replay)
    shutil.copytree(VRF_GOLDEN, replay)
    f = replay / "sw1" / "show_route_active_path_display_xml.txt"
    text = f.read_bytes().decode("utf-8")
    assert "<nh-type>Local</nh-type>" in text
    f.write_bytes(text.replace("<nh-type>Local</nh-type>", "<nh-type>Receive</nh-type>").encode("utf-8"))
    got = [route(r) for r in routes(SW1)]
    assert got == gold_rows("junos sw1") + JUNOS_INET6
    assert not any("receives the traffic itself" in r[-1] for r in got)


# ==================================================================================================
# Added on 2026-12-13 under the rulings B15 and B16 of DESIGN.md 91.7. Each test names its ruling.
# The tests above are unchanged.
# ==================================================================================================

@pytest.mark.parametrize("bad, more", [
    pytest.param("S   2001:DB8:8::/048 [1/0]", 1, id="B15-leading-zero-in-the-prefix-length"),
    pytest.param("\u00a0\u00a0\u00a0", 0, id="B15-a-line-of-no-break-spaces"),
    pytest.param("\u2003", 0, id="B15-a-line-of-one-em-space"),
])
def test_B15_lines_that_are_not_read(replay: Path, capsys: pytest.CaptureFixture[str], bad: str, more: int) -> None:
    # a route line with /048 is U1 and the via line under it U3 (as B5); a line of spaces that are not ASCII is
    # not blank (V1): it is U1, and the via line after it still belongs to the route above (B1)
    t = read(replay, v6([RA, VA, bad, VB] + FF, n=3))
    not_read(replay, capsys.readouterr().err, t, u1(V6, 8, bad, more) + rs(replay, "R1", V6))


def test_B16_families_holds_ints_only() -> None:
    for bad in [(4.0,), (6.0,), (4, 6.0), (4.0, 6)]:
        e = raises(ValueError, lambda: RouteTable(H4, families=bad))  # type: ignore[arg-type]
        assert str(e) == f"RouteTable: families is None, (4,), (6,) or (4, 6), not {bad!r}."
    assert RouteTable(H4 + H6, families=(4, 6)).families == (4, 6)
