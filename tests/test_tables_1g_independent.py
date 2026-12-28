"""Independent tests of step 1g of 0.4.0: NX-OS, ASA, AireOS, and Junos until the second half.

Written from the contract only (DESIGN.md 91.2 sections 2, 6, 8, 9, 10, 11 X75 to X81, 12; 90.61 for
C3 and M3; the rulings B1 to B14 of the build of step 1b, B4 and B14 above all), by a worker who never
read the code of step 1g. The builder may not edit this file: a disagreement goes to the orchestrator
with both readings. The readings taken where the contract can be read two ways are listed in the notes
of the test writer, kept outside the repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): what Bogolang did before 1g and must keep (section 6, 1g-1
  "the IPv4 table exactly as today", 1g-4, section 10 "Unchanged"). They compare with
  tests/tables_1gh_golden/today.json, captured once by tests/tables_1gh_golden/capture.py. They pass
  today and must pass after the build.
- NEW (every other test): the behaviour of 1g. They fail today.

Nothing is contacted: saved answers under BOGO_REPLAY, and the live transport replaced by a function
that fails.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import Route, routes, vrfs
from bogolang.snapshot import snapshot
from bogolang.topology import neighbors

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "tables_1gh_golden"
VRF_GOLDEN = TESTS / "vrf_golden" / "answers"
sys.path.insert(0, str(GOLDEN))

import gh_answers as A  # noqa: E402

TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))

N1 = Device(name="N1", ip=IP("192.0.2.105"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.106"), platform="asa")
SW1 = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
WLC1 = Device(name="WLC1", ip=IP("192.0.2.107"), platform="aireos")
BY_NAME = {"N1": N1, "FW1": FW1, "sw1": SW1, "WLC1": WLC1}

V4 = "show ip route"
A6 = IP("2001:db8::1")
SNAP = " snapshot() returned nothing."


# --- the words ------------------------------------------------------------------------------------

def u9(platform: str) -> str:
    return f"on platform {platform} this version of Bogolang reads the IPv4 table only"


def m19_device(d: Device, reason: str, call: str) -> str:
    # B4: the table of a vrf has the same words; READING 1g-R3: A is str(IP)
    tail = "Its IPv6 routes cannot be given." if call == "ipv6" else f"{call} cannot say whether a route exists."
    return f"The routing table of {d.name} was not read for IPv6: {reason}. {tail}"


def m19_ipv4_part(d: Device, call: str) -> str:
    return (f"This table holds the IPv4 routes of {d.name} only (t.ipv4). {call} cannot say whether an IPv6 route "
            "exists; use the whole table.")


def shown(line: str) -> str:
    s = line.rstrip()
    return s if len(s) <= 120 else s[:120] + "..."


def more(k: int) -> str:
    return "" if k == 0 else f", and {k} more"


def tail(command: str) -> str:
    return (" A table read without it could lack routes, so no table is given. This version of Bogolang does "
            "not read this form of line. The whole answer is the .text of s.show(\"" + command + "\") on a "
            "session from ssh(d).")


def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def saved(root: Path, name: str, command: str) -> str:
    return str(root / name / (slug(command) + ".txt"))


def suffix(root: Path, name: str, command: str) -> str:
    return f" Under --replay this answer is the saved file {saved(root, name, command)}."


def m3(d: Device, c: str, n: int, line: str, k: int = 0) -> str:
    return (f"{d.name} answered '{c}' with a network line that no route line follows, line {n}: "
            f"'{shown(line)}'{more(k)}." + tail(c))


def m9(d: Device, c: str, n: int, line: str) -> str:
    return (f"warning: {d.name} printed a log message inside its answer to '{c}', line {n}; it is not part of the "
            f"table: '{shown(line)}'")


# --- helpers --------------------------------------------------------------------------------------

def route(r: Route) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def unmask(value: Any, folder: Path) -> Any:
    if isinstance(value, str):
        return re.sub(r"<ANSWERS>([^ '\"]*)", lambda m: str(folder) + m[1].replace("/", os.sep), value)
    if isinstance(value, list):
        return [unmask(v, folder) for v in value]
    if isinstance(value, dict):
        return {k: unmask(v, folder) for k, v in value.items()}
    return value


def gold(key: str, folder: Path) -> dict[str, Any]:
    g: dict[str, Any] = unmask(TODAY["calls"][key], folder)
    # Changed on 2026-12-14 by DESIGN.md 91.10 1c-1, 1c-4: routes(d) on junos holds the 2 rows of inet6.0 of the same
    # answer; a proved instance asks for its IPv6 table, which the folder lacks (U8, one M33 line). The golden is
    # never made again: the change is written here by hand (91.10 3.5).
    if key == "sw1 global":
        g["result"]["routes"] = g["result"]["routes"] + [
            ["fe80::be24:11ff:fef8:f970/128", "Local", None, "fxp0.0", 0, 0,
             "Local fe80::be24:11ff:fef8:f970/128 is directly connected, fxp0.0"],
            ["ff02::2/128", "INET6", None, "", 0, 0, "INET6 ff02::2/128 has no next hop"]]
        g["result"]["len"] += 2
        g["result"]["repr"] = f"RouteTable({g['result']['len']} routes)"
    if key == "sw1 vrf BLUE":
        c = "show route active-path table BLUE.inet6.0 | display xml"
        g["err"] += (f"warning: sw1: the IPv6 routing table of the vrf 'BLUE' was not read: there is no saved answer "
                     f"for '{c}' under --replay (the file needed is {folder / 'sw1' / (device._slug(c) + '.txt')}; save "
                     "the answers again with --save-replay to see the IPv6 routes). The IPv4 table is given; an IPv6 "
                     "lookup on it is an error.\n")
    return g


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def warnings_of(err: str) -> list[str]:
    return [x for x in err.splitlines() if x.startswith("warning:")]


def outcome(fn: Callable[[], Any]) -> list[Any]:
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return [type(e).__name__, str(e)]
    return ["returned"]


def m19(fn: Callable[[], Any]) -> str:
    """D30: M19 is a ValueError (and not a VrfError)."""
    try:
        got = fn()
    except ValueError as e:
        assert type(e).__name__ != "VrfError"
        return str(e)
    pytest.fail(f"expected M19 (ValueError), the call returned {got!r}")


def refused(fn: Callable[[], Any]) -> str:
    try:
        got = fn()
    except ValueError as e:
        assert type(e).__name__ != "VrfError"
        return str(e)
    pytest.fail(f"expected ValueError, the call returned {got!r}")


def put(root: Path, name: str, command: str, text: str) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    with open(root / name / f"{slug(command)}.txt", "w", encoding="utf-8", newline="") as f:
        f.write(text)


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "answers"
    shutil.copytree(VRF_GOLDEN, folder)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-13T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def plant_ipv6_files(folder: Path) -> None:
    """IPv6 answers a send would find, so a command sent shows in the record (1g-2, D42, PF23)."""
    v6 = "IPv6 Routing Table - default - 1 entries\nL   FF00::/8 [0/0]\n     via Null0, receive\n"
    for name in ("N1", "FW1", "WLC1"):
        for c in ("show ipv6 route", "show ipv6 route vrf BLUE", "show ipv6 route vrf all"):
            put(folder, name, c, v6)


# key of the golden -> the call. The answers come from tests/vrf_golden (copied) or gh_answers.
READS: dict[str, tuple[Device, str, str | None]] = {
    "N1 global": (N1, "", None),
    "N1 vrf BLUE": (N1, "BLUE", None),
    "FW1 global": (FW1, "", None),
    "sw1 global": (SW1, "", None),
    "sw1 vrf BLUE": (SW1, "BLUE", None),
    "N1 synthetic": (N1, "", A.nxos(A.NXOS_ROUTES)),
    "N1 X80": (N1, "", A.nxos(["Route not found"])),
    "N1 X81": (N1, "", A.X81),
    "N1 blank and log": (N1, "", A.BLANK_AND_LOG),
}


def do_read(folder: Path, key: str) -> Any:
    d, vrf, text = READS[key]
    if text is not None:
        put(folder, d.name, V4, text)
    plant_ipv6_files(folder)
    return routes(d, vrf=vrf) if vrf else routes(d)


# ==================================================================================================
# STAYS
# ==================================================================================================

@pytest.mark.parametrize("key", list(READS))
def test_stays_ipv4_rows_record_and_stderr(replay: Path, capsys: pytest.CaptureFixture[str], key: str) -> None:
    # 1g-1: the IPv4 table exactly as today; 1g-2: nothing IPv6 sent (the record holds no IPv6 command,
    # though IPv6 files wait in the folder); 1g-1, G7: no M33 line (PF14, PF23). X75 to X77, X80, X81.
    g = gold(key, replay)
    t = do_read(replay, key)
    assert [route(r) for r in t] == g["result"]["routes"]
    assert len(t) == g["result"]["len"] and repr(t) == g["result"]["repr"]
    assert record() == g["record"]
    assert capsys.readouterr().err == g["err"]


@pytest.mark.parametrize("key, fn", [
    ("FW1 vrf BLUE", lambda: routes(FW1, vrf="BLUE")),
    ("WLC1 global", lambda: routes(WLC1)),
    ("N1 via first", None),
    ("N1 vrfs", lambda: vrfs(N1)),
    ("N1 neighbors", lambda: neighbors(N1)),
], ids=["asa-vrf-refused", "aireos-has-no-routes", "nxos-C4-off-PF47", "nxos-vrfs", "nxos-neighbors"])
def test_stays_errors(replay: Path, capsys: pytest.CaptureFixture[str], key: str,
                      fn: Callable[[], Any] | None) -> None:
    # 1g-1 (aireos: today's refusal), 1g-3 (C4 still off on nxos: a via line first stays M7, PF47),
    # 1g-4 (vrfs, neighbors as today), asa with a vrf as today
    plant_ipv6_files(replay)
    if fn is None:
        put(replay, "N1", V4, A.VIA_FIRST)
        fn = lambda: routes(N1)  # noqa: E731
    g = gold(key, replay)
    assert outcome(fn) == g["error"]
    assert record() == g["record"]
    assert capsys.readouterr().err == g["err"]


def test_stays_snapshot_of_nxos(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1g-4: snapshot(d) on nxos as today; nothing IPv6 sent (PF23)
    plant_ipv6_files(replay)
    g = gold("N1 snapshot", replay)
    s = snapshot(N1)
    assert [route(r) for r in routes(s)] == g["result"]["routes"]
    assert record() == g["record"]
    assert capsys.readouterr().err == g["err"]


# ==================================================================================================
# NEW: 1g-1, 1g-2 (X75, X76, X77)
# ==================================================================================================

# Changed on 2026-12-14 by DESIGN.md 91.10 1c-6: U9 is no longer given on junos, so "sw1 global" and "sw1 vrf
# BLUE" left this list (their new reads: tests/test_routes_junos6.py)
TABLES = [("N1 global", "nxos"), ("N1 vrf BLUE", "nxos"), ("FW1 global", "asa"), ("N1 synthetic", "nxos")]


@pytest.mark.parametrize("key, platform", TABLES, ids=[k for k, _ in TABLES])
def test_1g_1_families_4_and_U9(replay: Path, capsys: pytest.CaptureFixture[str], key: str, platform: str) -> None:
    # X75, X76, X77: families (4,), ipv6_unread U9, no M33 line, the record as today (PF14, PF23, PF13)
    g = gold(key, replay)
    t = do_read(replay, key)
    assert t.families == (4,) and type(t.families) is tuple  # D28
    assert t.ipv6_unread == u9(platform)
    assert warnings_of(capsys.readouterr().err) == warnings_of(g["err"])  # no M33 (G7, 1g-1)
    assert not any("ipv6" in c for _, c, _, _ in record())  # 1g-2, D42


@pytest.mark.parametrize("key, platform", TABLES, ids=[k for k, _ in TABLES])
def test_X75_X76_X77_ipv6_lookup_is_M19_with_U9(replay: Path, key: str, platform: str) -> None:
    # section 10 item 4: None becomes M19 on every platform (B14 ends with 1g); PF10, PF31
    d = READS[key][0]
    t = do_read(replay, key)
    assert m19(lambda: t.lookup(A6)) == m19_device(d, u9(platform), f"lookup({A6})")
    assert m19(lambda: t.lookup_all(A6)) == m19_device(d, u9(platform), f"lookup_all({A6})")
    assert m19(lambda: t.ipv6) == m19_device(d, u9(platform), "ipv6")
    # the IPv4 part answers as before
    assert t.lookup(IP(str(list(t)[0].net).split("/")[0])) is not None


@pytest.mark.parametrize("key", ["N1 global", "FW1 global", "sw1 global"])
def test_1g_t_ipv4_of_a_1g_table(replay: Path, key: str) -> None:
    # 1b-3 applied to the tables of 1g: t.ipv4 is the IPv4 rows, families (4,), ipv6_unread "";
    # an IPv6 question to it is M19 in the t.ipv4 form (PF31)
    d = READS[key][0]
    t = do_read(replay, key)
    p = t.ipv4
    # the IPv4 rows of t: on junos t holds inet6.0 too since DESIGN.md 91.10 1c-1 (2026-12-14)
    assert [route(r) for r in p] == [route(r) for r in t if r.net.version == 4]
    assert p.families == (4,) and p.ipv6_unread == ""
    assert p.ipv4 is p
    assert m19(lambda: p.lookup(A6)) == m19_ipv4_part(d, f"lookup({A6})")


def test_X76_asa_t_ipv6_is_M19(replay: Path) -> None:
    t = do_read(replay, "FW1 global")
    assert m19(lambda: t.ipv6) == m19_device(FW1, u9("asa"), "ipv6")


def test_PF23_nxos_never_reads_an_ipv6_answer(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # PF23: families (4, 6) on NX-OS. With an IPv6 answer in the folder that 1b's reader would read
    # whole, the table still holds no IPv6 row and says (4,).
    t = do_read(replay, "N1 synthetic")
    assert [r for r in t if r.net.version == 6] == []
    assert t.families == (4,)
    assert capsys.readouterr().err == ""


# ==================================================================================================
# NEW: 1g-3, the NX-OS network line with nothing under it (X78, X79)
# ==================================================================================================

def test_X78_network_line_with_another_network_line_under_it_is_M3(replay: Path) -> None:
    put(replay, "N1", V4, A.X78)
    assert refused(lambda: routes(N1)) == m3(N1, V4, 9, A.ALONE) + suffix(replay, "N1", V4)


def test_X79_network_line_as_the_last_line_is_M3(replay: Path) -> None:
    put(replay, "N1", V4, A.X79)
    assert refused(lambda: routes(N1)) == m3(N1, V4, 12, A.ALONE) + suffix(replay, "N1", V4)


def test_X78_the_record_row_stays_ok(replay: Path) -> None:
    # 90.61 W6: the record row of the read does not change (the device did not refuse)
    put(replay, "N1", V4, A.X78)
    refused(lambda: routes(N1))
    assert record() == [["N1", V4, True, ""]]


def test_X78_two_such_lines_name_the_first_and_count_the_other(replay: Path) -> None:
    # READING 1g-R5: MORE on nxos counts the other C3 lines (90.61 2.5 counts C1 to C5 and C7)
    put(replay, "N1", V4, A.X78_TWO)
    assert refused(lambda: routes(N1)) == m3(N1, V4, 9, A.ALONE, 1) + suffix(replay, "N1", V4)


def test_X78_in_a_vrf(replay: Path) -> None:
    c = "show ip route vrf BLUE"
    text = (VRF_GOLDEN / "N1" / "show_ip_route_vrf_blue.txt").read_text(encoding="utf-8")
    text = text.rstrip("\n") + "\n" + A.ALONE + "\n"
    put(replay, "N1", c, text)
    n = text.splitlines().index(A.ALONE) + 1
    assert refused(lambda: routes(N1, vrf="BLUE")) == m3(N1, c, n, A.ALONE) + suffix(replay, "N1", c)


def test_X78_in_a_snapshot(replay: Path) -> None:
    # 90.61 W1, W3: snapshot(d) all or nothing; the words of M3 with the replay and snapshot suffixes
    put(replay, "N1", V4, A.X78)
    assert refused(lambda: snapshot(N1)) == m3(N1, V4, 9, A.ALONE) + suffix(replay, "N1", V4) + SNAP


def test_C3_blank_and_log_lines_are_passed_over(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1g-3: "blank and log lines apart": a network line, a blank line, a log line, then its via lines,
    # is read whole, with M9. (Also a STAYS case; here with families (4,), so it fails today.)
    put(replay, "N1", V4, A.BLANK_AND_LOG)
    t = routes(N1)
    assert len(t) == 3 and t.families == (4,)
    n = A.BLANK_AND_LOG.splitlines().index(A.LOG_NXOS) + 1
    assert warnings_of(capsys.readouterr().err) == [m9(N1, V4, n, A.LOG_NXOS)]


def test_X80_route_not_found_keeps_its_rule(replay: Path) -> None:
    put(replay, "N1", V4, A.nxos(["Route not found"]))
    t = routes(N1)
    assert len(t) == 0 and t.families == (4,) and t.ipv6_unread == u9("nxos")


def test_PF33_C3_not_on_asa(replay: Path) -> None:
    # 1g-3 names nxos only: an ASA table is read as today (section 10 "Unchanged"). Note of 2026-12-13
    # (ruling 91.8 G8): C3 now holds on asa too; this table holds no network line alone, so it still reads
    # as today. The ASA cases of G8 are at the end of this file.
    g = gold("FW1 global", replay)
    t = routes(FW1)
    assert [route(r) for r in t] == g["result"]["routes"] and t.families == (4,)


# ==================================================================================================
# Added 2026-12-13 by the rulings on the merge and the code review of steps 1g and 1h (DESIGN.md 91.8
# G6, G7, and the review's uncaught planted faults of G1 to G4). Reversible by the owner. Written from
# the words of the rulings and of 90.61 (M3, M10), not from the code.
# ==================================================================================================

def m10(d: Device, c: str, n: int, line: str) -> str:
    # 90.61 M10, as 0.3.0 says it
    return (f"The known layout for '{c}' on platform {d.platform} cannot read this answer, line {n}: "
            f"'{shown(line)}'. .text and .lines hold the raw output.")


def numbered(text: str, line: str) -> int:
    return text.splitlines().index(line) + 1


WRAPPED = "    *via 192.0.2.2, Eth1/1, [110/41], 2d01h,"
NXOS_ROUTES_HEAD = A.NXOS_ROUTES[:2]


def test_G6_a_network_line_then_a_line_the_layout_refuses_is_M10_on_that_line(replay: Path) -> None:
    # G6: the line at fault is named (as ruling B1 of step 1b), M10 as in 0.3.0
    for after in ("something the layout does not know", ""):
        text = A.nxos(NXOS_ROUTES_HEAD + [A.ALONE] + ([after] if after else []) + ["something new"])
        put(replay, "N1", V4, text)
        assert refused(lambda: routes(N1)) == m10(N1, V4, numbered(text, after or "something new"),
                                                  after or "something new") + suffix(replay, "N1", V4)



def test_G6_the_pinned_example_a_wrapped_via_line_gives_what_0_3_0_gave(replay: Path) -> None:
    text = A.nxos(NXOS_ROUTES_HEAD + ["198.51.100.0/24, ubest/mbest: 1/0", WRAPPED, "    ospf-1, intra"])
    put(replay, "N1", V4, text)
    assert refused(lambda: routes(N1)) == m10(N1, V4, numbered(text, WRAPPED), WRAPPED) + suffix(replay, "N1", V4)
    assert refused(lambda: snapshot(N1)) == (m10(N1, V4, numbered(text, WRAPPED), WRAPPED) + suffix(replay, "N1", V4)
                                             + SNAP)


def test_G6_G13_a_network_line_alone_before_the_layout_stops_is_still_M3(replay: Path) -> None:
    # G1 (the first failing line in answer order speaks) with G6: C3 looks at the lines before the stop
    text = A.nxos(NXOS_ROUTES_HEAD + [A.ALONE] + A.NXOS_ROUTES[2:] + ["something new"])
    put(replay, "N1", V4, text)
    assert refused(lambda: routes(N1)) == m3(N1, V4, numbered(text, A.ALONE), A.ALONE) + suffix(replay, "N1", V4)


def test_G7_a_via_line_that_makes_no_route_right_after_a_network_line_is_M3(replay: Path) -> None:
    # G7 (P1): M3 on the network line; the via line is also a failing line of C7, so MORE counts it (G2)
    bad = "    *via 192.0.2.300, Eth1/1, [110/41], 2d01h, ospf-1, intra"
    text = A.nxos(NXOS_ROUTES_HEAD + [A.ALONE, bad] + A.NXOS_ROUTES[2:])
    put(replay, "N1", V4, text)
    assert refused(lambda: routes(N1)) == m3(N1, V4, numbered(text, A.ALONE), A.ALONE, 1) + suffix(replay, "N1", V4)


def test_G1_a_blank_line_does_not_end_the_wait_for_a_via_line(replay: Path) -> None:
    # 1g-3 "blank and log lines apart": a network line, a blank line, then another network line: M3
    text = A.nxos(NXOS_ROUTES_HEAD + [A.ALONE, ""] + A.NXOS_ROUTES[2:])
    put(replay, "N1", V4, text)
    assert refused(lambda: routes(N1)) == m3(N1, V4, numbered(text, A.ALONE), A.ALONE) + suffix(replay, "N1", V4)


@pytest.mark.parametrize("after", ["Route not found", 'IP Route Table for VRF "BLUE"',
                                   "'*' denotes best ucast next-hop"], ids=["G2-route-not-found", "G4-vrf-line",
                                                                            "G5-header-line"])
def test_G2_G4_G5_a_line_that_is_not_a_via_line_after_a_network_line_is_M3(replay: Path, after: str) -> None:
    # G4: Route not found, or a VRF line, right after a network line: M3; a line of the header the same
    text = A.nxos(NXOS_ROUTES_HEAD + [A.ALONE, after] + A.NXOS_ROUTES[2:])
    put(replay, "N1", V4, text)
    assert refused(lambda: routes(N1)) == m3(N1, V4, numbered(text, A.ALONE), A.ALONE) + suffix(replay, "N1", V4)


# --- G8: C3 on asa (the network line of the ASA layout: network and mask alone on their line) -----------

ASA_HEAD = ("Codes: L - local, C - connected, S - static\n\n"
            "Gateway of last resort is 198.51.100.1 to network 0.0.0.0\n\n"
            "S*       0.0.0.0 0.0.0.0 [1/0] via 198.51.100.1, outside\n")
ASA_NET = "S        203.0.113.0 255.255.255.0"
ASA_VIA = "           [1/0] via 198.51.100.2, outside"
ASA_C = "C        192.0.2.0 255.255.255.0 is directly connected, inside"
ASA_V4 = "show route"


def test_G8_asa_network_line_with_its_via_line_reads_whole(replay: Path) -> None:
    put(replay, "FW1", ASA_V4, ASA_HEAD + ASA_NET + "\n" + ASA_VIA + "\n")
    t = routes(FW1)
    assert [str(r.net) for r in t] == ["0.0.0.0/0", "203.0.113.0/24"]
    assert str(list(t)[1].next_hop) == "198.51.100.2"


@pytest.mark.parametrize("after", [[ASA_C], ["", ASA_VIA], []], ids=["another-route", "blank-then-via", "end"])
def test_G8_asa_network_line_with_nothing_under_it_is_M3(replay: Path, after: list[str]) -> None:
    text = ASA_HEAD + "\n".join([ASA_NET] + after) + "\n"
    put(replay, "FW1", ASA_V4, text)
    assert refused(lambda: routes(FW1)) == m3(FW1, ASA_V4, numbered(text, ASA_NET), ASA_NET) + suffix(
        replay, "FW1", ASA_V4)


def test_G8_G6_asa_a_refused_line_after_the_network_line_is_M10(replay: Path) -> None:
    text = ASA_HEAD + ASA_NET + "\nsomething new\n"
    put(replay, "FW1", ASA_V4, text)
    assert refused(lambda: routes(FW1)) == m10(FW1, ASA_V4, numbered(text, "something new"), "something new") + suffix(
        replay, "FW1", ASA_V4)


def test_G8_G13_asa_a_network_line_alone_before_the_layout_stops_is_M3(replay: Path) -> None:
    # G1: the first failing line in answer order speaks, also when the layout stops later
    text = ASA_HEAD + ASA_NET + "\n" + ASA_C + "\nsomething new\n"
    put(replay, "FW1", ASA_V4, text)
    assert refused(lambda: routes(FW1)) == m3(FW1, ASA_V4, numbered(text, ASA_NET), ASA_NET) + suffix(
        replay, "FW1", ASA_V4)
