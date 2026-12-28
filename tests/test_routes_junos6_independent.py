"""Independent tests of step 1c of 0.4.0: Junos routes on both families from the XML (DESIGN.md 91.10 sections 3,
8, 10 item 12, 11 X120 to X130, 12; 91.2 sections 2 and 8 for G7, G8, U6, U8, M19, M33).

Written from the contract only, by a worker who never read the code of step 1c. The builder may not edit this
file: a disagreement goes to the orchestrator with both readings. The readings taken where the contract can be
read two ways are listed in the notes of the test writer, kept outside the repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): what 0.3.0 did and step 1c must keep (3.3 "What stays as 0.3.0": the
  IPv4 rows, their order, the command of routes(d), every word of M8, J1, J2, J3, vrfs(d)). They compare with
  tests/pair1_golden/today.json, captured once at 10c2979 by tests/pair1_golden/capture.py. They pass today.
- NEW (every other test): the behaviour of 1c. They fail today, because the feature is missing.

Planted faults of 1c and the tests that catch them (section 12):
- PF57 (an inet6.0 failure failing the call, or an inet.0 failure kept): test_X122_*, test_stays_X123_*.
- PF90 (U9 still given on junos): test_X120_both_families_one_command.
- PF91 (Junos IPv6 rows before IPv4): test_X120_both_families_one_command.
- PF92 (a Junos VRF IPv6 read sent after a VrfError): test_stays_X130_vrf_error_sends_nothing_ipv6.
- PF93 (a Y.inet6.0 answer read as X): test_X128_*.
- PF105 (reversed by P7a on 2026-12-14: the J2 form of X.inet6.0 given U13 and M33, or given rows):
  test_X126_J2_form_is_no_ipv6_table.
- PF79 (stands: a Junos row printed as a receive row): test_X121_lookups.

Nothing is contacted: saved answers under BOGO_REPLAY, and the live transport replaced by a function that fails.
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

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "pair1_golden"
sys.path.insert(0, str(GOLDEN))

import p1_answers as A  # noqa: E402

TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))["routes"]

SW = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
A6 = IP("2001:db8::1")


# --- the words (section 8; 91.2 section 8) --------------------------------------------------------

def slug(command: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def saved(root: Path, command: str) -> str:
    return str(root / "sw1" / (slug(command) + ".txt"))


def tail(root: Path, command: str) -> str:
    return f"; under --replay this answer is the saved file {saved(root, command)}"


def u11(table: str, command: str, dest: str, root: Path) -> str:
    return (f"the table {table} of the answer to '{command}' holds a route Bogolang cannot read, destination "
            f"'{dest}'" + tail(root, command))


def u12(root: Path) -> str:
    return f"the answer to '{A.ROUTES}' holds no table inet6.0" + tail(root, A.ROUTES)


def u13(vrf: str, why: str, root: Path) -> str:
    c = A.cmd6(vrf)
    return f"the answer to '{c}' is not a route table '{vrf}.inet6.0' Bogolang reads: {why}" + tail(root, c)


def u8(root: Path, command: str) -> str:
    return (f"there is no saved answer for '{command}' under --replay (the file needed is {saved(root, command)}; "
            "save the answers again with --save-replay to see the IPv6 routes)")


def m33(reason: str, vrf: str = "") -> str:
    what = f"the IPv6 routing table of the vrf '{vrf}'" if vrf else "the IPv6 routing table"
    return (f"warning: sw1: {what} was not read: {reason}. The IPv4 table is given; an IPv6 lookup on it is an "
            "error.")


def m19(reason: str, call: str) -> str:
    then = "Its IPv6 routes cannot be given." if call == "ipv6" else f"{call} cannot say whether a route exists."
    return f"The routing table of sw1 was not read for IPv6: {reason}. {then}"


# --- helpers --------------------------------------------------------------------------------------

def route(r: Route) -> list[Any]:
    return [str(r.net), r.protocol, None if r.next_hop is None else str(r.next_hop), r.interface, r.distance,
            r.metric, str(r)]


def unmask(value: Any, folder: Path) -> Any:
    if isinstance(value, str):
        return re.sub(r"<ANSWERS>\\routes([^ '\"]*)", lambda m: str(folder) + m[1].replace("\\", os.sep), value)
    if isinstance(value, list):
        return [unmask(v, folder) for v in value]
    if isinstance(value, dict):
        return {k: unmask(v, folder) for k, v in value.items()}
    return value


def gold(key: str, folder: Path) -> dict[str, Any]:
    return unmask(TODAY[key], folder)


GOLD_V4 = TODAY["global"]["result"]["routes"]  # the IPv4 rows of 0.3.0 for the saved answer of F-B17
GOLD_V6 = TODAY["route_rows inet6.0 of global"]["result"]  # inet6.0 as today's route_rows reads it (1c-1, 1c-3)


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


def raised_m19(fn: Callable[[], Any]) -> str:
    try:
        got = fn()
    except ValueError as e:
        assert type(e).__name__ != "VrfError"
        return str(e)
    pytest.fail(f"expected M19 (ValueError), the call returned {got!r}")


def put(root: Path, command: str, text: str) -> None:
    (root / "sw1").mkdir(parents=True, exist_ok=True)
    with open(root / "sw1" / f"{slug(command)}.txt", "w", encoding="utf-8", newline="") as f:
        f.write(text)


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "answers"
    (folder / "sw1").mkdir(parents=True)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-14T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    put(folder, A.ROUTES, A.GLOBAL)
    return folder


def v4_rows(t: Any) -> list[list[Any]]:
    return [route(r) for r in t if r.net.version == 4]


def v6_rows(t: Any) -> list[list[Any]]:
    return [route(r) for r in t if r.net.version == 6]


# ==================================================================================================
# STAYS (3.3 "What stays as 0.3.0")
# ==================================================================================================

@pytest.mark.parametrize("key, text", [("global", A.GLOBAL), ("global F1", A.GLOBAL_F1),
                                       ("global no inet6", A.NO_INET6), ("global bad6 noentry", A.BAD6_NOENTRY),
                                       ("global bad6 v4dest", A.BAD6_V4DEST)])
def test_stays_ipv4_rows_their_order_and_the_command(replay: Path, key: str, text: str) -> None:
    # 1c-1: the rows of inet.0 read as today, in answer order, first; one command, as today (one record row)
    put(replay, A.ROUTES, text)
    g = gold(key, replay)
    t = routes(SW)
    assert v4_rows(t) == g["result"]["routes"]
    assert [route(r) for r in t][:len(g["result"]["routes"])] == g["result"]["routes"]
    assert [route(r) for r in t.ipv4] == g["result"]["routes"]  # 12.2 item 12: cured by .ipv4
    assert record() == g["record"]


def test_stays_X123_inet0_failure_fails_the_call_M8(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X123 [PF57]: an inet.0 rt with no rt-entry: M8, no table, as today (1c-1, 90.61 C8)
    put(replay, A.ROUTES, A.BAD4_NOENTRY)
    g = gold("global bad4 noentry X123", replay)
    assert outcome(lambda: routes(SW)) == g["raises"]
    assert record() == g["record"]
    assert capsys.readouterr().err == g["stderr"]


@pytest.mark.parametrize("vrf, text", [("BOGO-A", A.F2), ("BOGO-B", A.F3)])
def test_stays_vrf_ipv4_rows(replay: Path, vrf: str, text: str) -> None:
    # 1c-4: the IPv4 read and proof as today; the IPv4 rows first, in answer order
    put(replay, A.cmd4(vrf), text)
    put(replay, A.cmd6(vrf), A.V6_A)
    g = gold(f"vrf {vrf}", replay)
    t = routes(SW, vrf=vrf)
    assert [route(r) for r in t][:len(g["result"]["routes"])] == g["result"]["routes"]
    assert v4_rows(t) == g["result"]["routes"]
    assert record()[:1] == g["record"]


@pytest.mark.parametrize("vrf, text, form", [("BOGO", A.F8, "J1"), ("mgmt_junos", A.F6, "J2"), ("NOPE-X", A.F7, "J3")])
def test_stays_X130_vrf_error_sends_nothing_ipv6(replay: Path, capsys: pytest.CaptureFixture[str], vrf: str,
                                                 text: str, form: str) -> None:
    # X130 [PF92], 1c-5: J1, J2, J3 for X.inet.0: today's VrfError word for word, one record row, nothing IPv6
    # sent (an IPv6 answer waits in the folder, so a send would show in the record)
    put(replay, A.cmd4(vrf), text)
    put(replay, A.cmd6(vrf), A.junos_table((f"{vrf}.inet6.0", A.RT6_A)))
    g = gold(f"vrf {vrf}", replay)
    if form == "J2":  # changed 2026-12-15 (DESIGN.md 91.16, 1f-3, the X130 note): J2 now sends the IPv6 proof, and the
        t = routes(SW, vrf=vrf)  # table named exactly as asked proves an instance with IPv6 only (X161)
        assert v4_rows(t) == [] and len(v6_rows(t)) == 1 and t.families == (4, 6)
        assert record()[:1] == g["record"] and [r[1:3] for r in record()[1:]] == [[A.cmd6(vrf), True]]
        assert capsys.readouterr().err == ""
        return
    raises = g["raises"]
    if form == "J3":  # changed 2026-12-15 (DESIGN.md 91.16, M38): the hint names both families, the rest as today
        old = "vrfs(d) lists the routing instances that have an IPv4 table."
        assert raises[1].count(old) == 1
        raises = [raises[0], raises[1].replace(old, "vrfs(d) lists the routing instances that have an IPv4 or an IPv6 "
                                                     "table.")]
    assert outcome(lambda: routes(SW, vrf=vrf)) == raises
    assert g["raises"][0] == "VrfError"
    assert record() == g["record"]
    assert capsys.readouterr().err == g["stderr"]


def test_stays_vrfs(replay: Path) -> None:
    # 3.3: vrfs(d) stays as 0.3.0 (an IPv6-only instance is section 18, held back)
    put(replay, "show route instance | display xml", A.F9)
    g = gold("vrfs", replay)
    assert vrfs(SW) == g["result"]
    assert record() == g["record"]


def test_stays_snapshot_with_a_vrf_pair_one(replay: Path) -> None:
    # READING 5: D52 "1c changes no snapshot row and no snapshot file"; the IPv6 parts of a snapshot are step 1f-a
    # (X190). Until 1f-a lands, snapshot(d, vrfs=[X]) on junos sends what 0.3.0 sent. This test holds for pair one
    # only: X190 of step 1f-a replaces it.
    from bogolang.snapshot import snapshot
    for cmd, f in (("show interfaces terse | display xml", "show_interfaces_terse_display_xml.txt"),
                   ("show configuration", "show_configuration.txt"),
                   (A.JLLDP, "show_lldp_neighbors_detail_display_xml.txt")):
        put(replay, cmd, A.read(TESTS / "vrf_golden" / "answers" / "sw1" / f))
    put(replay, A.cmd4("BOGO-A"), A.F2)
    put(replay, A.cmd6("BOGO-A"), A.V6_A)
    g = gold("snapshot vrfs BOGO-A", replay)
    s = snapshot(SW, vrfs=["BOGO-A"])
    # changed 2026-12-14 (DESIGN.md 91.10 1f-5, 1f-6, X190): step 1f-a is built. The IPv4 rows stay those of 0.3.0, the
    # IPv6 rows follow them, and the table BOGO-A.inet6.0 is asked once, after the commands of 0.3.0

    def v4(rows: list[Any]) -> list[list[str]]:
        return [[r[c] for c in r.columns] for r in rows if ":" not in r["network"]]

    assert s.families == (4, 6)
    assert v4(s.routes) == g["result"]["routes"]
    assert {k: v4(v) for k, v in s.vrf_routes.items()} == g["result"]["vrf_routes"]
    assert record() == g["record"] + [["sw1", A.cmd6("BOGO-A"), True, ""]]


# ==================================================================================================
# NEW: 1c-1, 1c-3, 1c-6 (X120, X121)
# ==================================================================================================

def test_X120_both_families_one_command(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X120 [PF90, PF91]: the IPv4 rows as today, then two IPv6 rows in answer order; families (4, 6),
    # ipv6_unread ""; nothing on standard error; one record row (1c-1, 1c-6)
    t = routes(SW)
    assert [route(r) for r in t] == GOLD_V4 + GOLD_V6
    assert [str(r.net) for r in t][-2:] == ["fe80::be24:11ff:fef8:f970/128", "ff02::2/128"]
    assert t.families == (4, 6) and type(t.families) is tuple
    assert t.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    assert record() == gold("global", replay)["record"]


def test_X120_saved_answer_with_instances_reads_inet6_only_of_the_global_tables(replay: Path) -> None:
    # 1c-1: the rows of inet.0, then those of inet6.0, from the same answer; never BOGO-A.inet.0 rows
    put(replay, A.ROUTES, A.GLOBAL_F1)
    t = routes(SW)
    assert [route(r) for r in t] == GOLD_V4 + GOLD_V6
    assert t.families == (4, 6)


def test_X121_lookups(replay: Path) -> None:
    # X121 [PF79]: lookup(ff02::2) the MultiRecv row with no next hop and no interface, its str not "receives"
    # (1c-3, D12); lookup(2001:db8::1) is None; t.ipv4 as 0.3.0's table
    t = routes(SW)
    r = t.lookup(IP("ff02::2"))
    assert r is not None and str(r.net) == "ff02::2/128"
    assert r.next_hop is None and not r.interface
    assert "receives" not in str(r)
    assert str(r) == GOLD_V6[1][-1]  # it prints as today's Junos rows do
    assert t.lookup(A6) is None
    assert t.lookup_all(A6) == []
    assert [route(x) for x in t.ipv4] == GOLD_V4
    assert t.ipv4.families == (4,) and t.ipv4.ipv6_unread == ""
    assert [route(x) for x in t.ipv6] == GOLD_V6


def test_1c_3_link_local_lookup_finds_the_slash_128_row(replay: Path) -> None:
    # 1c-3: "A lookup of a link-local address can then find a /128 row"
    r = routes(SW).lookup(IP("fe80::be24:11ff:fef8:f970"))
    assert r is not None and str(r.net) == "fe80::be24:11ff:fef8:f970/128" and r.interface == "fxp0.0"


def test_1c_6_ipv6_lookup_that_was_M19_with_U9_now_answers(replay: Path) -> None:
    # 12.2 item 12: "An IPv6 lookup that raised M19 with U9 now answers"
    t = routes(SW)
    assert t.lookup(IP("ff02::2")) is not None
    assert "this version of Bogolang reads the IPv4 table only" not in t.ipv6_unread


def test_READING1_empty_inet6_table_is_read(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # READING 1: a route-table named inet6.0 with no rt is "a route-table named inet6.0" (not U12): read, no row
    put(replay, A.ROUTES, A.EMPTY_INET6)
    t = routes(SW)
    assert [route(r) for r in t] == GOLD_V4
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == ""


# ==================================================================================================
# NEW: 1c-2 (X122, X124)
# ==================================================================================================

@pytest.mark.parametrize("text, dest", [(A.BAD6_NOENTRY, A.NOENTRY6_DEST), (A.BAD6_V4DEST, A.V4DEST)],
                         ids=["rt-with-no-rt-entry", "version-4-destination"])
def test_X122_inet6_route_not_read_is_U11(replay: Path, capsys: pytest.CaptureFixture[str], text: str,
                                         dest: str) -> None:
    # X122 [PF57]: U11 naming inet6.0 and the destination; IPv4 kept; families (4,); M33 once; lookup of IPv6
    # M19 quoting U11 (1c-2, G7, G1: ALL the IPv6 rows dropped)
    put(replay, A.ROUTES, text)
    t = routes(SW)
    reason = u11("inet6.0", A.ROUTES, dest, replay)
    assert [route(r) for r in t] == GOLD_V4
    assert t.families == (4,) and t.ipv6_unread == reason
    assert warnings_of(capsys.readouterr().err) == [m33(reason)]
    assert raised_m19(lambda: t.lookup(A6)) == m19(reason, f"lookup({A6})")
    assert raised_m19(lambda: t.ipv6) == m19(reason, "ipv6")
    assert record() == gold("global", replay)["record"]


def test_X124_no_inet6_table_is_U12(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X124: a whole answer with no inet6.0 table: U12, M33 (1c-2, D53)
    put(replay, A.ROUTES, A.NO_INET6)
    t = routes(SW)
    assert [route(r) for r in t] == GOLD_V4
    assert t.families == (4,) and t.ipv6_unread == u12(replay)
    assert warnings_of(capsys.readouterr().err) == [m33(u12(replay))]
    assert raised_m19(lambda: t.lookup_all(A6)) == m19(u12(replay), f"lookup_all({A6})")


# ==================================================================================================
# NEW: 1c-4 (X125 to X129)
# ==================================================================================================

def vrf_read(replay: Path, v6: str | None, vrf: str = "BOGO-A") -> Any:
    put(replay, A.cmd4(vrf), A.F2 if vrf == "BOGO-A" else A.F3)
    if v6 is not None:
        put(replay, A.cmd6(vrf), v6)
    return routes(SW, vrf=vrf)


GOLD_A4 = TODAY["vrf BOGO-A"]["result"]["routes"]
GOLD_A6 = TODAY["route_rows BOGO-A.inet6.0"]["result"]


def test_X125_vrf_both_parts_two_record_rows(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X125: X.inet.0 proved, X.inet6.0 with one route: both parts, two record rows (1c-4, G8: IPv6 last)
    t = vrf_read(replay, A.V6_A)
    assert [route(r) for r in t] == GOLD_A4 + GOLD_A6
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    assert record() == [["sw1", A.cmd4("BOGO-A"), True, ""], ["sw1", A.cmd6("BOGO-A"), True, ""]]


def check_not_read(replay: Path, capsys: pytest.CaptureFixture[str], t: Any, reason: str) -> None:
    # 1c-4: "In each not read case: IPv4 rows only, families (4,), M33 once in its VRF form"
    assert [route(r) for r in t] == GOLD_A4
    assert t.families == (4,) and t.ipv6_unread == reason
    assert warnings_of(capsys.readouterr().err) == [m33(reason, "BOGO-A")]
    assert raised_m19(lambda: t.lookup(A6)) == m19(reason, f"lookup({A6})")  # B4: M19 does not name the vrf


def test_X126_J2_form_is_no_ipv6_table(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X126 [PF105]. Changed on 2026-12-14 by P7a (DESIGN.md 91.10 1c-4 as amended, D76; 91.11 P7a): the J2 form for
    # X.inet6.0 after the IPv4 proof is an instance with no IPv6 table: its IPv4 rows, no IPv6 row, families (4, 6),
    # ipv6_unread "", nothing on standard error, and an IPv6 lookup answers None (no M19). It was U13 under P7.
    t = vrf_read(replay, A.V6_J2)
    assert [route(r) for r in t] == GOLD_A4
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == ""
    assert t.lookup(A6) is None
    assert len(record()) == 2  # the command was sent: its record row (G5)


def test_X127_J3_form_is_U13(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X127: the J3 form: U13 "it says 'No routing tables matching specification'" (end full stop removed)
    t = vrf_read(replay, A.V6_J3)
    check_not_read(replay, capsys, t, u13("BOGO-A", "it says 'No routing tables matching specification'", replay))


def test_X127_not_the_xml_asked_is_U13_with_the_words_of_reply(replay: Path,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    # X127: an answer that is not the XML asked: U13 with the words of junosxml.reply after "as asked: ".
    # READING 2: the end full stop of those words is removed (a reason has no full stop at the end, section 8).
    t = vrf_read(replay, A.V6_NOTXML)
    check_not_read(replay, capsys, t, u13("BOGO-A", "the answer is not complete XML", replay))


def test_X127_refusal_line_is_U13_READING2(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # READING 2: reply says "it said 'error: ...'." ; the end full stop goes
    t = vrf_read(replay, A.V6_ERRLINE)
    check_not_read(replay, capsys, t, u13("BOGO-A", "it said 'error: syntax error, expecting <command>: inet6'",
                                          replay))


def test_X127_refusal_line_with_full_stops_READING2(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # READING 2, ruled 2026-12-14 (DESIGN.md 91.11 C7): {why} is made by the code vrfs() uses for the same words
    # (90.48 "Step 4c, 6."): the full stops at the end of the quoted words go too
    t = vrf_read(replay, "error: syntax error..\n")
    check_not_read(replay, capsys, t, u13("BOGO-A", "it said 'error: syntax error'", replay))


def test_X128_other_table_is_U13_one_name(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X128 [PF93]: Y.inet6.0 only: U13 "it holds the table 'Y.inet6.0'"; never its rows
    t = vrf_read(replay, A.V6_Y)
    check_not_read(replay, capsys, t, u13("BOGO-A", "it holds the table 'Y.inet6.0'", replay))


def test_X128_other_tables_is_U13_two_names(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X128 [PF93]: two other tables: "it holds the tables 'Y.inet6.0', 'Z.inet6.0'"
    t = vrf_read(replay, A.V6_YZ)
    check_not_read(replay, capsys, t, u13("BOGO-A", "it holds the tables 'Y.inet6.0', 'Z.inet6.0'", replay))


def test_READING6_its_own_table_beside_another_is_read(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # READING 6: an answer that holds X.inet6.0 and also Y.inet6.0 "holds a route-table named X.inet6.0 whose
    # routes route_rows reads": X's rows are read, never Y's (as J1 reads X.inet.0 when it is among the names)
    t = vrf_read(replay, A.V6_A_AND_Y)
    assert [route(r) for r in t] == GOLD_A4 + GOLD_A6
    assert t.families == (4, 6)
    assert capsys.readouterr().err == ""


def test_READING6_two_tables_of_its_name_are_both_read(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # READING 6, ruled 2026-12-14 (DESIGN.md 91.11 C8): as the IPv4 read of 90.48 5.2.3 (DECISION 51), "only the
    # tables of that exact name": two tables named X.inet6.0 give the rows of both, in answer order
    t = vrf_read(replay, A.junos_table(("BOGO-A.inet6.0", A.RT6_A), ("BOGO-A.inet6.0", A.RT6_A)))
    assert [route(r) for r in t] == GOLD_A4 + GOLD_A6 + GOLD_A6
    assert t.families == (4, 6)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("text, dest", [(A.V6_A_BAD, A.NOENTRY6_DEST), (A.V6_A_V4DEST, A.V4DEST)],
                         ids=["rt-with-no-rt-entry", "version-4-destination"])
def test_1c_4_route_not_read_in_vrf_table_is_U11(replay: Path, capsys: pytest.CaptureFixture[str], text: str,
                                                dest: str) -> None:
    # 1c-4: a route that route_rows refuses, or a destination that is not version 6: U11 naming X.inet6.0
    t = vrf_read(replay, text)
    check_not_read(replay, capsys, t, u11("BOGO-A.inet6.0", A.cmd6("BOGO-A"), dest, replay))


def test_X129_0_3_0_replay_folder_is_U8(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X129: a 0.3.0 replay folder: U8, no IPv6 record row, M33 (1b-8)
    t = vrf_read(replay, None)
    check_not_read(replay, capsys, t, u8(replay, A.cmd6("BOGO-A")))
    assert record() == [["sw1", A.cmd4("BOGO-A"), True, ""]]


def test_X129_the_real_0_3_0_folder_of_vrf_golden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    # X129 on a folder saved by 0.3.0 (tests/vrf_golden/answers-2, whose BLUE.inet.0 answer also holds a
    # BLUE.inet6.0 table: the IPv4 answer is never read for IPv6, 1c-4 reads X.inet6.0 from its own command)
    folder = tmp_path / "answers"
    shutil.copytree(TESTS / "vrf_golden" / "answers-2", folder)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    t = routes(SW, vrf="BLUE")
    c6 = A.cmd6("BLUE")
    reason = u8(folder, c6)
    assert all(r.net.version == 4 for r in t) and len(t) == 2
    assert t.families == (4,) and t.ipv6_unread == reason
    assert warnings_of(capsys.readouterr().err) == [m33(reason, "BLUE")]
    assert [c for _, c, _, _ in record()] == [A.cmd4("BLUE")]


def test_G8_a_saved_answer_that_cannot_be_opened_is_U6(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1c-4, G8, 91.7 B12: an Exception of the read gives U6 ("reading 'C' failed: TYPE: WORDS"), IPv4 kept. A
    # folder in place of the saved file cannot be opened (the TYPE and WORDS are those of the system).
    put(replay, A.cmd4("BOGO-A"), A.F2)
    (replay / "sw1" / (slug(A.cmd6("BOGO-A")) + ".txt")).mkdir()
    t = routes(SW, vrf="BOGO-A")
    assert [route(r) for r in t] == GOLD_A4 and t.families == (4,)
    assert t.ipv6_unread.startswith(f"reading '{A.cmd6('BOGO-A')}' failed: ")
    assert not t.ipv6_unread.endswith(".")
    assert warnings_of(capsys.readouterr().err) == [m33(t.ipv6_unread, "BOGO-A")]

