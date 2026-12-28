"""Independent tests of step 1a of 0.4.0 (DESIGN.md 91.2 section 3, messages M20 to M26 of section 8,
cases X1 to X20 of section 11, item 7 of section 10, planted faults PF37 to PF43, PF48, PF56, PF77, PF78), as amended
by DESIGN.md 91.4 (rulings T2 to T6 for step 1a; cases X103 to X110; planted faults PF81 to PF83), and by the
rulings R1 to R4 given after the code review of step 1a (to be DESIGN.md 91.5; cases X111 to X115).

Written from the contract only, by a worker who never read the implementation. The builder of step 1a
may not edit this file: a disagreement goes to the orchestrator with both readings. Every place where
the contract can be read two ways carries a comment `# READING: ...`.

Two kinds of test:
- COMPATIBILITY (names start with test_c_): what must stay exactly as Bogolang did at commit 9da1301,
  compared against tests/tables_golden/today.json (never captured again). They pass before and after 1a.
- NEW BEHAVIOUR of 1a (every other test): each named with its case X or its rule 1a-N. They fail before
  1a, for the reason given in the report of the test writer.

Nothing is contacted: every read is a saved answer of tests/tables_golden/answers (and, for the cases of 91.4,
tests/tables_golden/added, written by hand; today.json holds nothing of them) under BOGO_REPLAY, and
the live transport is replaced by a function that fails. The functions are called directly (no program
is checked), so the file runs in one small process.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from bogolang import device
from bogolang.device import Device, ssh
from bogolang.net import IP
from bogolang.snapshot import snapshot
from bogolang.topology import neighbors, topology

TESTS = Path(__file__).resolve().parent
GOLDEN_DIR = TESTS / "tables_golden"
GOLDEN: dict[str, Any] = json.loads((GOLDEN_DIR / "today.json").read_text(encoding="utf-8"))
ADDED_DIR = GOLDEN_DIR / "added"
# The devices of the answers added for 91.4 (platform, address); made up, document ranges only.
ADDED: dict[str, list[str]] = {
    "lldp-x103": ["iosxe", "192.0.2.31"], "lldp-x103b": ["iosxe", "192.0.2.32"], "lldp-x103c": ["iosxe", "192.0.2.33"],
    "lldp-out": ["iosxe", "192.0.2.34"], "cdp-other": ["iosxe", "192.0.2.35"], "cdp-x107": ["iosxe", "192.0.2.36"],
    "cdp-x108": ["iosxe", "192.0.2.37"], "lldp-x108": ["iosxe", "192.0.2.38"], "if-x110": ["iosxe", "192.0.2.39"],
    "if-logonly": ["iosxe", "192.0.2.40"], "wlc-x104": ["aireos", "203.0.113.51"], "wlc-x105": ["aireos", "203.0.113.52"],
    "nx-x105": ["nxos", "198.51.100.47"], "fw-x105": ["asa", "198.51.100.11"], "fw-x110": ["asa", "198.51.100.12"],
    "fw-loadfor": ["asa", "198.51.100.14"], "fw-logonly": ["asa", "198.51.100.13"],
    # The rulings after the code review (R1 to R4) and the cases the review found missing.
    "nxl-x111": ["nxos", "198.51.100.48"], "nxl-x111b": ["nxos", "198.51.100.49"],
    "lldp-x112": ["iosxe", "192.0.2.42"], "lldp-x114": ["iosxe", "192.0.2.43"], "lldp-x115": ["iosxe", "192.0.2.44"],
    "wlc-x113a": ["aireos", "203.0.113.53"], "wlc-x113b": ["aireos", "203.0.113.54"],
    "nx-x6e": ["nxos", "198.51.100.50"], "nx-x6f": ["nxos", "198.51.100.51"], "nx-hdr": ["nxos", "198.51.100.52"],
    "nxc-other": ["nxos", "198.51.100.53"], "cdp-noportid": ["iosxe", "192.0.2.45"],
    "if-loadafter": ["iosxe", "192.0.2.46"], "cdp-x116": ["ios", "192.0.2.47"], "cdp-x116b": ["ios", "192.0.2.48"],
    "nxl-x118": ["nxos", "198.51.100.54"], "nxl-x118b": ["nxos", "198.51.100.55"], "nxl-x119": ["nxos", "198.51.100.56"],
    "nxl-twoports": ["nxos", "198.51.100.57"], "nx-x6crcr": ["nxos", "198.51.100.58"], "cdp-nr": ["iosxe", "192.0.2.49"],
    "if-crcr": ["iosxe", "192.0.2.50"], "cdp-crlfblank": ["ios", "192.0.2.51"],
}
CALLS: dict[str, Any] = GOLDEN["calls"]

CDP = "show cdp neighbors detail"
LLDP = "show lldp neighbors detail"
IFB = "show ip interface brief"
ASA_IFB = "show interface ip brief"
WLC_IFB = "show interface summary"
JLLDP = "show lldp neighbors detail | display xml"
JIF = "show interfaces terse | display xml"

RETURNED = " snapshot() returned nothing."


# --- helpers ---------------------------------------------------------------------------------------

def slug(command: str) -> str:
    """The slug rule of the saved files (docs/devices.md, Saved outputs), by its words."""
    return re.sub(r"[^a-z0-9]+", "_", command.lower())


def dev(name: str) -> Device:
    platform, ip = GOLDEN["devices"][name] if name in GOLDEN["devices"] else ADDED[name]
    return Device(name=name, ip=IP(ip), platform=platform)


def answer(name: str, command: str) -> str:
    p = (ADDED_DIR if name in ADDED else GOLDEN_DIR / "answers") / name / f"{slug(command)}.txt"
    return p.read_text(encoding="utf-8")


def line_of(name: str, command: str, line: str, nth: int = 1) -> int:
    """The number (from 1, str.splitlines()) of the nth line of the answer equal to `line`."""
    seen = 0
    for i, ln in enumerate(answer(name, command).splitlines(), 1):
        if ln == line:
            seen += 1
            if seen == nth:
                return i
    raise AssertionError(f"line {line!r} not in the answer of {name}")


def shown(line: str) -> str:
    """G6 / 90.61 2.5: LINE is the line with the spaces at its end removed, cut at 120 with '...'."""
    s = line.rstrip()
    return s if len(s) <= 120 else s[:120] + "..."


def under_replay(root: Path, name: str, command: str) -> str:
    return f" Under --replay this answer is the saved file {Path(root) / name / (slug(command) + '.txt')}."


def in_snapshot(msg: str, root: Path, name: str, command: str) -> str:
    """G6: the suffixes of 90.61 2.5, in this order, after the message, in snapshot(d) under --replay."""
    return msg + under_replay(root, name, command) + RETURNED


def m20(d: str, c: str, n: int, line: str, more: str = "") -> str:
    return (f"{d} answered '{c}' with a line Bogolang cannot read in its list of interfaces, line {n}: "
            f"'{shown(line)}'{more}. A list read without it could lack interfaces, so no list is given. The whole "
            f"answer is the .text of s.show(\"{c}\") on a session from ssh(d).")


def m21(d: str, c: str, n: int, line: str, more: str = "") -> str:
    return (f"{d} answered '{c}' with an interface the known layout leaves out, line {n}: '{shown(line)}'{more}. "
            f"A list read without it could lack interfaces, so no list is given. The whole answer is the .text "
            f"of s.show(\"{c}\") on a session from ssh(d).")


def m22(d: str, c: str, first: str | None) -> str:
    said = "It said nothing." if first is None else f"It said: '{first}'."
    return (f"{d} did not answer '{c}' with a list of interfaces. {said} A list read from it could lack "
            f"interfaces, so no list is given. Read it again.")


def m23_first(d: str, c: str, k: int, j: int) -> str:
    return f"{d} answered '{c}' with {k} neighbour entries, and the known layout read {j} of them."


def m23(d: str, c: str, k: int, j: int) -> str:
    return (m23_first(d, c, k, j) + " A list read from it could lack neighbours, so no list is given. The whole "
            f"answer is the .text of s.show(\"{c}\") on a session from ssh(d).")


def m24_first(d: str, c: str, name: str, n: int, line: str) -> str:
    return (f"{d} answered '{c}' with an address line Bogolang cannot read under the neighbour '{name}', "
            f"line {n}: '{shown(line)}'.")


def m24(d: str, c: str, name: str, n: int, line: str) -> str:
    return (m24_first(d, c, name, n, line) + " A list read without it could lack an address, so no list is "
            f"given. The whole answer is the .text of s.show(\"{c}\") on a session from ssh(d).")


def m25(protocol: str, d: str, why: str) -> str:
    return f"neighbors(): the {protocol} answer of {d} could not be read whole: {why} It gives no neighbours."


def m9(d: str, c: str, n: int, line: str) -> str:
    return f"warning: {d} printed a log message inside its answer to '{c}', line {n}; it is not part of the table: '{line}'"


def m10(c: str, platform: str, n: int, line: str) -> str:
    return (f"The known layout for '{c}' on platform {platform} cannot read this answer, line {n}: "
            f"'{shown(line)}'. .text and .lines hold the raw output.")


def rows(rs: Any) -> list[dict[str, Any]]:
    return [{c: r[c] for c in r.columns} for r in rs]


def shape_snapshot(s: Any) -> dict[str, Any]:
    # changed 2026-12-14 (DESIGN.md 91.10 1e-5, 1d-b, step 1f-a): a snapshot of ios, iosxe or junos gives its neighbour
    # rows the last column mgmt_addresses, and its interface rows ipv6_address when it read IPv6; both are left out
    # here, so the rows are compared with the goldens of step 1a, column for column. Their own tests are in
    # tests/test_snapshot_ipv6.py and tests/test_interfaces_ipv6.py.
    # Narrowed at the merge, 2026-12-14: a column is left out only where its rule adds it, and only as the last
    # column, so a stray column on another platform, or ipv6_address when IPv6 was not read, still fails.
    def old(rs: Any, column: str, added: bool) -> list[dict[str, Any]]:
        out = rows(rs)
        if added:
            assert all(list(r)[-1] == column for r in out), column
            out = [{k: v for k, v in r.items() if k != column} for r in out]
        return out

    return {"neighbors": old(s.neighbors, "mgmt_addresses", s.platform in ("ios", "iosxe", "junos")),
            "interfaces": old(s.interfaces, "ipv6_address", getattr(s, "families", None) == (4, 6))}


def no_m35(err: str) -> str:
    """Standard error without the one M35 line of a snapshot of ios or iosxe under these folders of step 1a, which
    hold no IPv6 answer (DESIGN.md 91.10 1f-5, X167; added 2026-12-14)."""
    # narrowed at the merge, 2026-12-14: one whole M35 line at most is taken out; a second one stays and fails (once)
    lines = err.splitlines(keepends=True)
    hits = [i for i, x in enumerate(lines) if re.fullmatch(
        r"warning: \S+: snapshot\(\): the IPv6 part was not read: there is no saved answer for 'show ipv6 route' "
        r"under --replay \(the file needed is .*\)\. The snapshot holds the IPv4 part only\.\n", x)]
    return "".join(x for i, x in enumerate(lines) if i != (hits[0] if hits else -1))


def shape_neighbors(ns: Any) -> list[list[Any]]:
    return [[n.device, str(n.local_port), n.name, n.port, n.platform, None if n.ip is None else str(n.ip),
             n.source] for n in ns]


def shape_topology(t: Any) -> dict[str, Any]:
    return {"nodes": list(t.nodes), "links": [[k.a, str(k.a_port), k.b, str(k.b_port)] for k in t.links],
            "failed": [list(f) for f in t.failed]}


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def golden_record(key: str, root: Path) -> list[list[Any]]:
    return [[r[0], r[1], r[2], None if r[3] is None else r[3].replace("<ANSWERS>", str(root))]
            for r in CALLS[key]["record"]]


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


def fails(fn: Any, kind: type = ValueError) -> str:
    try:
        got = fn()
    except kind as e:
        return str(e)
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"expected {kind.__name__}, got {type(e).__name__}: {e}")
    pytest.fail(f"expected {kind.__name__}, the call returned {got!r}")


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "answers"
    shutil.copytree(GOLDEN_DIR / "answers", folder)
    shutil.copytree(ADDED_DIR, folder, dirs_exist_ok=True)
    monkeypatch.setenv("BOGO_REPLAY", str(folder))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("BOGO_DRY", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-09T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return folder


def golden_result(key: str) -> Any:
    out = CALLS[key]
    assert "result" in out, f"today's call {key} raised: {out.get('raises')}"
    return out["result"]


# === COMPATIBILITY: what stays as 0.3.0 (section 10 item 7, "Unchanged"; X1, X8, X17, X18, X20) =========

SNAPSHOT_STAYS = ["if-x1", "if-x1b", "if-hdr", "fw-clean", "wlc-clean", "cdp-x8", "cdp-v6after", "lldp-x12",
                  "lldp-x18", "good-x14", "j-clean", "j-chassis", "wlc-x20"]


@pytest.mark.parametrize("name", SNAPSHOT_STAYS)
def test_c_snapshot_stays(replay: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    # X1 (IOS of F-A4's shape: Load for, Time source, header, rows padded to 80, unset/NVRAM/manual), X8 (two
    # clean CDP entries), X20 (AireOS CDP with an IPv6 line after the IPv4 one), a header with no row (1a-3 asks
    # for "no row and no header" before M22), a Junos LLDP entry with a chassis id and no name (1a-8 asks for
    # neither). A snapshot on ios and iosxe reads CDP only (lldp-x12 holds a bad LLDP answer that it never sends).
    got = shape_snapshot(snapshot(dev(name)))
    assert got == golden_result(f"snapshot {name}")
    assert record() == golden_record(f"snapshot {name}", replay)
    assert no_m35(capsys.readouterr().err) == ""  # changed 2026-12-14 (91.10 1f-5): M35 under a 0.3.0 folder


NX_SNAPSHOT_STAYS = ["nx-clean", "nxc-clean", "nxc-x19a", "nxl-x16", "nxl-x17a"]


@pytest.mark.parametrize("name", NX_SNAPSHOT_STAYS)
def test_c_nxos_snapshot_no_unnumbered_column(replay: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    # 91.4 T2 (settles the earlier reading), PF82: a list with no unnumbered row has exactly the columns of 0.3.0,
    # so the rows equal today's golden and no row has the column `unnumbered`. X19: `Interface address(es): 1` is
    # read (nxc-x19a).
    s = snapshot(dev(name))
    got = shape_snapshot(s)
    want = golden_result(f"snapshot {name}")
    assert got == want
    assert all("unnumbered" not in r.columns for r in s.interfaces)
    assert record() == golden_record(f"snapshot {name}", replay)
    assert capsys.readouterr().err == ""


NEIGHBORS_STAY = ["cdp-x8", "cdp-v6after", "wlc-clean", "wlc-x7", "wlc-x20", "nxc-clean", "nxc-x19a",
                  "nxl-x17a", "nxl-x17b", "nxl-x17c", "lldp-x18", "j-clean", "j-chassis", "good-x14"]


@pytest.mark.parametrize("name", NEIGHBORS_STAY)
def test_c_neighbors_stay(replay: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    # X8, X17 (NX-OS LLDP: an entry with no System Name, `not advertised`, a name of two words: one neighbour, no
    # error), X18 (IOS LLDP: an entry with no System Name: one neighbour, no error; PF41), X19 (`Interface
    # address(es): 1`), X20, section 10 item 7 ("still gives no neighbour, as today"); PF77.
    got = shape_neighbors(neighbors(dev(name)))
    assert got == golden_result(f"neighbors {name}")
    assert record() == golden_record(f"neighbors {name}", replay)
    assert capsys.readouterr().err == ""


TABLES_STAY = [("if-x1", IFB), ("if-x2", IFB), ("nx-x6", IFB), ("cdp-x9", CDP), ("cdp-x10", CDP),
               ("nxc-x19b", CDP), ("nxl-x17a", LLDP)]


@pytest.mark.parametrize("name,command", TABLES_STAY)
def test_c_output_table_unchanged(replay: Path, name: str, command: str) -> None:
    # Section 3 scope and 90.61 decision 8: Output.table() called by a program does not change (X2 "Output.table()
    # as today"; PF56). nx-x6: the table keeps passing over the unnumbered lines; cdp-x10 and nxc-x19b keep the
    # layout's own address.
    with ssh(dev(name)) as s:
        got = rows(s.show(command).table())
    assert got == golden_result(f"table {name} {command}")


TABLES_RAISE = [("nx-x7", IFB), ("fw-x7", ASA_IFB), ("wlc-x7", WLC_IFB)]


@pytest.mark.parametrize("name,command", TABLES_RAISE)
def test_c_output_table_keeps_its_words(replay: Path, name: str, command: str) -> None:
    # 90.61 M10: "Only when the reader of routes or snapshot reads; Output.table() keeps today's words."
    with ssh(dev(name)) as s:
        text = fails(lambda: s.show(command).table())
    assert ["ValueError", text] == CALLS[f"table {name} {command}"]["raises"]


def test_c_topology_good_device_stays(replay: Path) -> None:
    # 1a-7 and 75.2: a device with one answer that could be read keeps its links.
    got = shape_topology(topology([dev("good-x14")], parallel=1))
    want = golden_result("topology both-x14 good-x14")
    assert got["failed"] == []
    assert got["links"] == [k for k in want["links"] if "good-x14" in (k[0], k[2])]


# === 1a-1: IOS and IOS-XE interface lists (X1 to X5) ==================================================

@pytest.mark.parametrize("name", ["if-x2", "if-x2ios"])
def test_X2_unknown_line_is_M20(replay: Path, name: str) -> None:
    # X2, 1a-1, PF37: an unknown line in `show ip interface brief` fails snapshot with M20, the line named.
    line = "Interface GigabitEthernet0/0/3 is being reset"
    n = line_of(name, IFB, line)
    assert n == 4
    text = fails(lambda: snapshot(dev(name)))
    assert text == in_snapshot(m20(name, IFB, n, line), replay, name, IFB)


def test_X2_two_unknown_lines_say_more(replay: Path) -> None:
    # X2 with MORE (G6, 90.61 2.5: `, and K more`): the first failing line is named, the others counted.
    line = "Interface GigabitEthernet0/0/3 is being reset"
    n = line_of("if-x2m", IFB, line)
    text = fails(lambda: snapshot(dev("if-x2m")))
    assert text == in_snapshot(m20("if-x2m", IFB, n, line, ", and 1 more"), replay, "if-x2m", IFB)


def test_X2_record_row_stays_ok(replay: Path) -> None:
    # G5 and 90.61 W6: the run-record row of the read does not change: the device did not refuse it.
    fails(lambda: snapshot(dev("if-x2")))
    assert ["if-x2", IFB, True] in [r[:3] for r in record()]


@pytest.mark.parametrize("name,line", [
    ("if-x3a", "GigabitEthernet0/0/3   unassigned      YES unset  up                    testing"),
    ("if-x3b", "GigabitEthernet0/0/3   unassigned      YES unset  down                  downstream"),
])
def test_X3_protocol_word_not_up_or_down_is_M20(replay: Path, name: str, line: str) -> None:
    # X3, 1a-1 ("a line a rule of the layout reads and that makes a row, matched to its end"): `testing` makes no
    # row (unknown line); `downstream` is matched by the layout only in part (today a row with proto `down`).
    text = fails(lambda: snapshot(dev(name)))
    assert text == in_snapshot(m20(name, IFB, line_of(name, IFB, line), line), replay, name, IFB)


def test_X4_log_line_is_M9_and_the_rows(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X4, 1a-1 ("Log lines out first with M9"), PF48. The rows are those of the answer without the log line.
    # 91.4 T6.18: M9 keeps the words of 90.61 2.5, "it is not part of the table", word for word.
    line = "%LINK-3-UPDOWN: Interface GigabitEthernet0/0/2, changed state to down"
    s = snapshot(dev("if-x4"))
    assert shape_snapshot(s) == golden_result("snapshot if-x4")
    err = no_m35(capsys.readouterr().err)  # changed 2026-12-14 (91.10 1f-5): M35 under a 0.3.0 folder
    assert err.splitlines() == [m9("if-x4", IFB, line_of("if-x4", IFB, line), line)]


def test_X5_empty_is_M22(replay: Path) -> None:
    # X5, 1a-3: an empty answer: M22 "It said nothing."
    text = fails(lambda: snapshot(dev("if-x5")))
    assert text == in_snapshot(m22("if-x5", IFB, None), replay, "if-x5", IFB)


def test_1a_3_blank_lines_only_is_M22(replay: Path) -> None:
    # 1a-3, 91.4 T3, T5, T6.19: an answer of blank lines only is M22 "It said nothing." (FIRST is the first line
    # that is not blank).
    text = fails(lambda: snapshot(dev("if-x5b")))
    assert text == in_snapshot(m22("if-x5b", IFB, None), replay, "if-x5b", IFB)


def test_1a_3_no_row_no_header_with_words_is_M20(replay: Path) -> None:
    # 91.4 T3 (settles the earlier reading the other way): a line that cannot be read speaks first, also with no
    # header and no row: M20 naming line 1, no MORE. M22 only when no line fails.
    line = "Interface information is not available"
    assert line_of("if-said", IFB, line) == 1
    text = fails(lambda: snapshot(dev("if-said")))
    assert text == in_snapshot(m20("if-said", IFB, 1, line), replay, "if-said", IFB)


# === 1a-2: NX-OS, ASA, AireOS interface lists (X6, X7) ===============================================

def test_X6_nxos_unnumbered_two_lines_are_one_row(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X6, 1a-2, D51, section 10 item 7, PF38: one row, ip_address empty, the lender in `unnumbered`, the vrf of
    # its block, the three state columns as for a numbered line, in answer order between its neighbours.
    s = snapshot(dev("nx-x6"))
    got = rows(s.interfaces)
    want = [
        {"vrf": "default", "interface": "Vlan10", "ip_address": "192.0.2.10", "status": "admin-up",
         "link": "link-up", "proto": "protocol-up", "unnumbered": ""},
        {"vrf": "blue", "interface": "Vlan20", "ip_address": "203.0.113.10", "status": "admin-up",
         "link": "link-up", "proto": "protocol-up", "unnumbered": ""},
        {"vrf": "blue", "interface": "mti6", "ip_address": "", "status": "admin-up",
         "link": "link-up", "proto": "protocol-up", "unnumbered": "loopback0"},
        {"vrf": "blue", "interface": "Vlan30", "ip_address": "203.0.113.30", "status": "admin-down",
         "link": "link-down", "proto": "protocol-down", "unnumbered": ""},
    ]
    assert got == want
    assert all("unnumbered" in r.columns for r in s.interfaces)  # 91.4 T2, PF82: on every row of this list
    assert len(got) == len(golden_result("snapshot nx-x6")["interfaces"]) + 1  # section 10 item 7: one more
    assert rows(s.neighbors) == golden_result("snapshot nx-x6")["neighbors"]
    assert capsys.readouterr().err == ""


def test_X6_unnumbered_with_no_bracket_line_is_M21(replay: Path) -> None:
    # X6: an `unnumbered` line with no bracket line under it: M21, the line named.
    line = "mti6                 unnumbered      protocol-up/link-up/admin-up"
    text = fails(lambda: snapshot(dev("nx-x6a")))
    assert text == in_snapshot(m21("nx-x6a", IFB, line_of("nx-x6a", IFB, line), line), replay, "nx-x6a", IFB)


def test_X6_blank_line_between_is_M21(replay: Path) -> None:
    # X6: a blank line between the two lines: M21 naming the unnumbered line.
    # 91.4 T6.2: the bracket line left alone after it is an M21 line and is counted: `, and 1 more`.
    line = "mti6                 unnumbered      protocol-up/link-up/admin-up"
    text = fails(lambda: snapshot(dev("nx-x6b")))
    assert text == in_snapshot(m21("nx-x6b", IFB, line_of("nx-x6b", IFB, line), line, ", and 1 more"),
                               replay, "nx-x6b", IFB)


def test_X6_other_state_words_is_M21(replay: Path) -> None:
    # X6: `protocol-up/link-up` (two state words): M21 naming that line.
    # 91.4 T6.2, T6.4: the bracket line under it is an M21 line too and is counted: `, and 1 more`.
    line = "mti6                 unnumbered      protocol-up/link-up"
    text = fails(lambda: snapshot(dev("nx-x6c")))
    assert text == in_snapshot(m21("nx-x6c", IFB, line_of("nx-x6c", IFB, line), line, ", and 1 more"),
                               replay, "nx-x6c", IFB)


def test_X6_lone_bracket_line_is_M21(replay: Path) -> None:
    # X6: a lone bracket line: M21, the line named (its spaces in front kept, G6).
    line = "                     (loopback0)"
    text = fails(lambda: snapshot(dev("nx-x6d")))
    assert text == in_snapshot(m21("nx-x6d", IFB, line_of("nx-x6d", IFB, line), line), replay, "nx-x6d", IFB)


@pytest.mark.parametrize("name,command,platform,line", [
    ("nx-x7", IFB, "nxos", "Interface Vlan40 is being created"),
    ("fw-x7", ASA_IFB, "asa", "Interface GigabitEthernet0/3 is being reset"),
    # 91.4 T6.15: P is the platform word `aireos`.
    ("wlc-x7", WLC_IFB, "aireos", "Interface guest-lan is being created"),
])
def test_X7_unknown_line_is_M10_naming_the_line(replay: Path, name: str, command: str, platform: str,
                                                line: str) -> None:
    # X7, 1a-2: the layout's own Error rule refuses the line; its words become M10 with the line, in snapshot.
    text = fails(lambda: snapshot(dev(name)))
    assert text == in_snapshot(m10(command, platform, line_of(name, command, line), line), replay, name, command)


@pytest.mark.parametrize("name,command", [("nx-empty", IFB), ("fw-empty", ASA_IFB)])
def test_1a_3_empty_on_nxos_and_asa_is_M22(replay: Path, name: str, command: str) -> None:
    # 91.4 T5 (settles the earlier reading): an empty interface answer is M22 on all five platforms; on nxos, asa
    # and aireos it was an empty list.
    text = fails(lambda: snapshot(dev(name)))
    assert text == in_snapshot(m22(name, command, None), replay, name, command)


# === 1a-4 to 1a-7: neighbours (X9 to X20) =============================================================

def test_X9_cdp_entry_lost_is_M23(replay: Path) -> None:
    # X9, 1a-4, PF39: two `Device ID:` lines, one entry the layout loses (no `Version :` line): M23.
    text = fails(lambda: snapshot(dev("cdp-x9")))
    assert text == in_snapshot(m23("cdp-x9", CDP, 2, 1), replay, "cdp-x9", CDP)


def test_X13_cdp_entry_lost_in_neighbors_is_M25(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X13, 1a-7, D5, PF43: one line on standard error (M25, WHY the first sentence of M23), no CDP neighbour,
    # the LLDP one kept, nothing raised.
    got = shape_neighbors(neighbors(dev("cdp-x9")))
    assert got == [["cdp-x9", "Gi1/0/2", "access-sw3", "Gi1/0/50", "", "192.0.2.3", "lldp"]]
    assert capsys.readouterr().err.splitlines() == [m25("CDP", "cdp-x9", m23_first("cdp-x9", CDP, 2, 1))]


def test_1a_4_cdp_row_without_ports_is_M23(replay: Path) -> None:
    # 1a-4: "every row must have a local port and a neighbour port ... Else M23". The first entry has no
    # `Interface:` line. 91.4 T6.9: K counts the `Device ID:` lines (2) and J the rows with both ports (1).
    text = fails(lambda: snapshot(dev("cdp-noport")))
    assert text == in_snapshot(m23("cdp-noport", CDP, 2, 1), replay, "cdp-noport", CDP)


def test_X10_cdp_ipv6_first_gives_the_ipv4_address(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X10, 1a-6, PF40: the IPv4 address is the first `IP address:` line of `Entry address(es)`, whatever comes
    # before it. Today the address is lost (empty, None).
    s = snapshot(dev("cdp-x10"))
    want = golden_result("snapshot cdp-x10")
    want["neighbors"][0]["mgmt_address"] = "192.0.2.2"
    assert shape_snapshot(s) == want
    got = shape_neighbors(neighbors(dev("cdp-x10")))
    expect = golden_result("neighbors cdp-x10")
    expect[0][5] = "192.0.2.2"
    assert got == expect
    assert no_m35(capsys.readouterr().err) == ""  # changed 2026-12-14 (91.10 1f-5): M35 under a 0.3.0 folder


def test_X11_cdp_clns_line_is_M24(replay: Path) -> None:
    # X11, 1a-5, PF40: a `CLNS address:` line in an address block is no known address line: M24, no MORE.
    line = "  CLNS address: 49.0001.0000.0000.0002.00"
    n = line_of("cdp-x11", CDP, line)
    text = fails(lambda: snapshot(dev("cdp-x11")))
    assert text == in_snapshot(m24("cdp-x11", CDP, "access-sw2.example.net", n, line), replay, "cdp-x11", CDP)


def test_X11_in_neighbors_is_M25(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1a-7 with M24: one line, no CDP neighbour, the LLDP one kept.
    line = "  CLNS address: 49.0001.0000.0000.0002.00"
    got = shape_neighbors(neighbors(dev("cdp-x11")))
    assert got == [["cdp-x11", "Gi1/0/2", "access-sw3", "Gi1/0/50", "", "192.0.2.3", "lldp"]]
    why = m24_first("cdp-x11", CDP, "access-sw2.example.net", line_of("cdp-x11", CDP, line), line)
    assert capsys.readouterr().err.splitlines() == [m25("CDP", "cdp-x11", why)]


def test_X12_ios_lldp_unknown_address_line_is_M25(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X12, 1a-5: an unknown indented line in `Management Addresses`: M24, so in neighbors() M25 and no LLDP
    # neighbour (the CDP answer has none). 91.4 T6.17: NAME of an LLDP entry is its first System Name. 91.4 T4: the
    # `NSAP:` line stays M24.
    line = "    NSAP: 49.0001.0000.0000.0003.00"
    got = shape_neighbors(neighbors(dev("lldp-x12")))
    assert got == []
    why = m24_first("lldp-x12", LLDP, "access-sw3", line_of("lldp-x12", LLDP, line), line)
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", "lldp-x12", why)]


def test_1a_4_ios_lldp_entries_counted_by_local_intf(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 1a-4, D50: two `Local Intf:` lines and one row with a local port (no dash line between the entries): M23,
    # so in neighbors() M25 and no LLDP neighbour.
    got = shape_neighbors(neighbors(dev("lldp-lost")))
    assert got == []
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", "lldp-lost", m23_first("lldp-lost", LLDP, 2, 1))]


def test_X14_both_answers_not_whole_in_topology(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X14, 1a-7, 75.2: CDP and LLDP both not whole: the device goes to .failed with today's reason; the other
    # device keeps its links.
    t = shape_topology(topology([dev("both-x14"), dev("good-x14")], parallel=1))
    assert t["failed"] == [["both-x14", "the neighbour answers could not be read"]]
    want = golden_result("topology both-x14 good-x14")
    assert t["links"] == [k for k in want["links"] if "good-x14" in (k[0], k[2])]
    err = capsys.readouterr().err.splitlines()
    assert m25("CDP", "both-x14", m23_first("both-x14", CDP, 2, 1)) in err
    assert m25("LLDP", "both-x14", m23_first("both-x14", LLDP, 2, 1)) in err


def test_1a_7_one_answer_not_whole_in_topology(replay: Path) -> None:
    # 1a-7, 75.2: with one answer read (LLDP), the device keeps the links of that answer only.
    t = shape_topology(topology([dev("cdp-x9")], parallel=1))
    assert t["failed"] == []
    assert t["links"] == [["access-sw3", "Gi1/0/50", "cdp-x9", "Gi1/0/2"]]


@pytest.mark.parametrize("name", ["nxl-x16", "nxl-case"])
def test_X16_nxos_lldp_entry_lost_is_M25(replay: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    # X16, 1a-4, D50: two `Chassis id:` lines (any case of `id`: nxl-case writes `Chassis ID:`), one named entry
    # lost by the layout (no `Vlan ID:` line): M23, so M25 and no LLDP neighbour; the CDP one kept.
    got = shape_neighbors(neighbors(dev(name)))
    assert got == [[name, "Eth1/1", "SW1", "Ethernet1/1", "N9K-C93180YC-EX", "198.51.100.11", "cdp"]]
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", name, m23_first(name, LLDP, 2, 1))]


def test_X19_nxos_cdp_ipv6_listed_first_gives_ipv4(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X19, 1a-6, PF78, section 10 item 7: on nxos the address is the first `IPv4 Address:` line of
    # `Mgmt address(es)`. Today the layout gives the IPv6 one (2001:db8::11).
    s = snapshot(dev("nxc-x19b"))
    want = golden_result("snapshot nxc-x19b")
    assert want["neighbors"][0]["mgmt_address"] == "2001:db8::11"  # what today gives
    assert rows(s.neighbors)[0]["mgmt_address"] == "198.51.100.11"
    got = shape_neighbors(neighbors(dev("nxc-x19b")))
    assert got[0] == ["nxc-x19b", "Eth1/1", "SW1", "Ethernet1/1", "N9K-C93180YC-EX", "198.51.100.11", "cdp"]
    assert got[1:] == golden_result("neighbors nxc-x19b")[1:]
    assert capsys.readouterr().err == ""


def test_X20_blank_line_ends_a_block(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # X20, 1a-5, PF42: a blank line inside a block ends it; an address after it: M24 (snapshot), M25 (neighbors).
    line = "  IP address: 192.0.2.99"
    n = line_of("wlc-x20b", CDP, line)
    text = fails(lambda: snapshot(dev("wlc-x20b")))
    assert text == in_snapshot(m24("wlc-x20b", CDP, "core-sw1.example.net", n, line), replay, "wlc-x20b", CDP)
    capsys.readouterr()
    assert shape_neighbors(neighbors(dev("wlc-x20b"))) == []
    why = m24_first("wlc-x20b", CDP, "core-sw1.example.net", n, line)
    assert capsys.readouterr().err.splitlines() == [m25("CDP", "wlc-x20b", why)]


# === 1a-8: Junos (X15) ================================================================================

M26_LLDP = ("j-x15 answered 'show lldp neighbors detail | display xml' with an entry that names nothing: "
            "lldp-neighbor-information number 2 has no lldp-remote-system-name or lldp-remote-chassis-id. A list "
            "read without it could lack neighbours, so no list is given.")


def test_X15_junos_lldp_entry_with_no_name_and_no_chassis_is_M26(replay: Path) -> None:
    # X15, 1a-8: an `lldp-neighbor-information` with neither `lldp-remote-system-name` nor
    # `lldp-remote-chassis-id`: M26 in snapshot.
    # 91.4 T6.12 (settles the earlier reading): the exact words, WHAT word for word, then the suffixes of G6.
    text = fails(lambda: snapshot(dev("j-x15")))
    assert text == M26_LLDP + under_replay(replay, "j-x15", JLLDP) + RETURNED


def test_X15_junos_in_neighbors(replay: Path) -> None:
    # 1a-8 in neighbors(), 91.4 T6.12 (settles the earlier reading): M26 is raised, with no M25 line; the replay
    # suffix is added, the snapshot suffix is not. Today the entry is dropped in silence.
    text = fails(lambda: neighbors(dev("j-x15")))
    assert text == M26_LLDP + under_replay(replay, "j-x15", JLLDP)


def test_1a_8_junos_physical_interface_with_no_name_is_M26(replay: Path) -> None:
    # 1a-8: a `physical-interface` with no `name`: M26 (the second one of the answer).
    # 91.4 T6.12 (settles the earlier reading): WHAT is `name`, ENTRIES `interfaces`; then the suffixes of G6.
    text = fails(lambda: snapshot(dev("j-ifname")))
    assert text == ("j-ifname answered 'show interfaces terse | display xml' with an entry that names nothing: "
                    "physical-interface number 2 has no name. A list read without it could lack interfaces, so no "
                    "list is given." + under_replay(replay, "j-ifname", JIF) + RETURNED)


# === 91.4: rulings on the build of step 1a (T2 to T6.22; X103 to X110; PF81 to PF83) ===================
# The answers of these cases are in tests/tables_golden/added, made from copies of answers/ with the edits
# built by a script kept outside the repository.
# Every expected value below is written by hand from the contract.

LOG_IF = "%LINK-3-UPDOWN: Interface Ethernet1/2, changed state to down"
LOG_IF2 = "%LINK-3-UPDOWN: Interface GigabitEthernet0/0/2, changed state to down"
OTHER = "    Other: 00 11 22 33 FF 44 55"


def test_X103_ios_lldp_other_line_is_passed_over(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.4 T4, X103, PF81: `Other: TEXT` under `Management Addresses:` is passed over and not kept: two neighbours,
    # the second with the address of its `IP:` line, nothing on standard error.
    got = shape_neighbors(neighbors(dev("lldp-x103")))
    assert got == [["lldp-x103", "Gi1/0/2", "access-sw3", "Gi1/0/50", "", "192.0.2.7", "lldp"],
                   ["lldp-x103", "Gi1/0/48", "edge-rt1", "Gi0/0/0", "", "192.0.2.254", "lldp"]]
    assert capsys.readouterr().err == ""


def test_X103_ios_lldp_other_line_with_no_ip_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.4 T4, X103: the same with no `IP:` line: the neighbour with no address.
    got = shape_neighbors(neighbors(dev("lldp-x103b")))
    assert got == [["lldp-x103b", "Gi1/0/2", "access-sw3", "Gi1/0/50", "", None, "lldp"],
                   ["lldp-x103b", "Gi1/0/48", "edge-rt1", "Gi0/0/0", "", "192.0.2.254", "lldp"]]
    assert capsys.readouterr().err == ""


def test_X103_ios_lldp_other_with_nothing_after_is_M24(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.4 T4 (chosen by the writer of 91.4), X103, PF81: `Other:` with nothing after the colon is M24 naming that
    # line; in neighbors() M25 and no LLDP neighbour (the CDP answer has none).
    line = "    Other:"
    got = shape_neighbors(neighbors(dev("lldp-x103c")))
    assert got == []
    why = m24_first("lldp-x103c", LLDP, "access-sw3", line_of("lldp-x103c", LLDP, line), line)
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", "lldp-x103c", why)]


def test_T4_ios_lldp_other_outside_a_block_is_passed_over(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.4 T4 (chosen by the writer of 91.4), PF81: an `Other:` line outside a block is not an address line (T6.5
    # does not take it) and is passed over. The answer is lldp-x18's with the line after `Auto Negotiation` of its
    # second entry (which has no System Name, so it gives no neighbour, X18).
    assert line_of("lldp-out", LLDP, OTHER) > 0
    got = shape_neighbors(neighbors(dev("lldp-out")))
    assert got == [["lldp-out", "Gi1/0/48", "edge-rt1", "Gi0/0/0", "", "192.0.2.254", "lldp"]]
    assert capsys.readouterr().err == ""


def test_T4_cdp_other_line_is_M24(replay: Path) -> None:
    # 91.4 T4, PF81: `Other:` is added for LLDP on ios and iosxe only, not for CDP: in a CDP address block, M24.
    line = "  Other: 00 11 22 33 FF 44 55"
    n = line_of("cdp-other", CDP, line)
    text = fails(lambda: snapshot(dev("cdp-other")))
    assert text == in_snapshot(m24("cdp-other", CDP, "access-sw2.example.net", n, line), replay, "cdp-other", CDP)


def test_X104_aireos_empty_interface_answer_is_M22(replay: Path) -> None:
    # 91.4 T5, X104: AireOS, an empty `show interface summary`: M22 "It said nothing."
    text = fails(lambda: snapshot(dev("wlc-x104")))
    assert text == in_snapshot(m22("wlc-x104", WLC_IFB, None), replay, "wlc-x104", WLC_IFB)


@pytest.mark.parametrize("name,command,clean", [
    ("nx-x105", IFB, "nx-clean"), ("fw-x105", ASA_IFB, "fw-clean"), ("wlc-x105", WLC_IFB, "wlc-clean")])
def test_X105_log_line_in_interface_answer_is_M9(replay: Path, capsys: pytest.CaptureFixture[str], name: str,
                                                 command: str, clean: str) -> None:
    # 91.4 T6.13, T6.18, X105: a log line inside an NX-OS, ASA or AireOS interface answer is taken out with M9, and
    # the list is as without it (the answer of `clean` with the log line added; the rest of the device the same).
    s = snapshot(dev(name))
    assert shape_snapshot(s) == golden_result(f"snapshot {clean}")
    assert capsys.readouterr().err.splitlines() == [m9(name, command, line_of(name, command, LOG_IF), LOG_IF)]
    assert [r[1:3] for r in record()] == [r[1:3] for r in golden_record(f"snapshot {clean}", replay)]


def test_X106_snapshot_sends_nothing_after_the_interface_table_fails(replay: Path) -> None:
    # 91.4 T6.20, X106, PF83: the interface answer fails M20: no record row for `show running-config`. The order of
    # the reads is the global routes, the neighbours, the interfaces, the configuration.
    fails(lambda: snapshot(dev("if-x2")))
    assert [r[:3] for r in record()] == [["if-x2", "show ip route", True], ["if-x2", CDP, True],
                                         ["if-x2", IFB, True]]


def test_X106_snapshot_sends_nothing_after_the_neighbour_table_fails(replay: Path) -> None:
    # 91.4 T6.20, X106, PF83: the CDP answer fails M23: no record row for `show ip interface brief` and none for
    # `show running-config`.
    fails(lambda: snapshot(dev("cdp-x9")))
    assert [r[:3] for r in record()] == [["cdp-x9", "show ip route", True], ["cdp-x9", CDP, True]]


def test_X107_cdp_entry_lost_and_unknown_address_line_is_M23(replay: Path) -> None:
    # 91.4 T6.8, X107: one entry lost (cdp-x9's answer) and a `CLNS address:` line: M23 speaks, not M24.
    text = fails(lambda: snapshot(dev("cdp-x107")))
    assert text == in_snapshot(m23("cdp-x107", CDP, 2, 1), replay, "cdp-x107", CDP)


def test_X108_cdp_ip_address_line_with_ipv6_value_is_M24(replay: Path) -> None:
    # 91.4 T6.6, X108: `IP address: 2001:db8::3` (the line names IPv4, the value is IPv6): M24.
    line = "  IP address: 2001:db8::3"
    n = line_of("cdp-x108", CDP, line)
    text = fails(lambda: snapshot(dev("cdp-x108")))
    assert text == in_snapshot(m24("cdp-x108", CDP, "access-sw2.example.net", n, line), replay, "cdp-x108", CDP)


def test_X108_ios_lldp_oid_followed_by_blank_line_is_M24(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.4 T6.7, X108: an `OID:` line followed by a blank line: M24 naming the `OID:` line; in neighbors() M25 and
    # no LLDP neighbour (the CDP answer has none).
    line = "    OID:"
    got = shape_neighbors(neighbors(dev("lldp-x108")))
    assert got == []
    why = m24_first("lldp-x108", LLDP, "access-sw3", line_of("lldp-x108", LLDP, line), line)
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", "lldp-x108", why)]


def test_X109_junos_topology_device_in_failed_with_M26(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.4 T6.12, X109: the device goes to .failed with the M26 words as its reason, with the replay suffix and not
    # the snapshot suffix; nothing on standard error.
    t = shape_topology(topology([dev("j-x15")], parallel=1))
    assert t["failed"] == [["j-x15", M26_LLDP + under_replay(replay, "j-x15", JLLDP)]]
    assert capsys.readouterr().err == ""


def test_X110_asa_one_unknown_line_is_M10(replay: Path) -> None:
    # 91.4 T3, X110: an ASA interface answer of one unknown line: M10 naming line 1.
    line = "Interface information is not available"
    text = fails(lambda: snapshot(dev("fw-x110")))
    assert text == in_snapshot(m10(ASA_IFB, "asa", 1, line), replay, "fw-x110", ASA_IFB)


def test_X110_ios_load_for_and_time_source_only_is_M22(replay: Path) -> None:
    # 91.4 T6.22, X110: an IOS-XE interface answer of `Load for ...` and `Time source is ...` only: M22 naming the
    # `Load for` line.
    first = "Load for five secs: 2%/0%; one minute: 3%; five minutes: 3%"
    assert line_of("if-x110", IFB, first) == 1
    text = fails(lambda: snapshot(dev("if-x110")))
    assert text == in_snapshot(m22("if-x110", IFB, first), replay, "if-x110", IFB)


def test_T6_22_asa_load_for_line_is_M10(replay: Path) -> None:
    # 91.4 T6.22: on nxos, asa and aireos the lines `Load for ...` and `Time source is ...` are not known: M10
    # naming the first.
    line = "Load for five secs: 2%/0%; one minute: 3%; five minutes: 3%"
    text = fails(lambda: snapshot(dev("fw-loadfor")))
    assert text == in_snapshot(m10(ASA_IFB, "asa", 1, line), replay, "fw-loadfor", ASA_IFB)


@pytest.mark.parametrize("name,command", [("if-logonly", IFB), ("fw-logonly", ASA_IFB)])
def test_T6_21_log_lines_only_is_M9_each_then_M22(replay: Path, capsys: pytest.CaptureFixture[str], name: str,
                                                  command: str) -> None:
    # 91.4 T6.21 (chosen by the writer of 91.4), T6.19: an answer of two log lines and a blank line between: one M9
    # line per log message, then M22 "It said nothing."
    text = fails(lambda: snapshot(dev(name)))
    assert text == in_snapshot(m22(name, command, None), replay, name, command)
    assert capsys.readouterr().err.splitlines() == [m9(name, command, 1, LOG_IF2), m9(name, command, 3, LOG_IF)]


# === After the code review of step 1a: DESIGN.md 91.5, rulings R1 to R4 and R7, cases X111 to X116, and the cases ===
# the review found missing. The answers are in tests/tables_golden/added, each a copy of a folder of answers/ with
# one file edited (made by a script kept outside the repository).


@pytest.mark.parametrize("name", ["nxl-x111", "nxl-x111b"])
def test_X111_nxos_lldp_row_on_the_wrong_local_port_is_M23(replay: Path, capsys: pytest.CaptureFixture[str],
                                                           name: str) -> None:
    # 91.5 R1, X111, PF84: entry A (R2 on Eth1/1, no `Vlan ID:` line, so the layout makes no row of it) and entry B
    # (Eth1/2, no `System Name:` line; nxl-x111b: `System Name: not advertised`, so counted as read with no row). The
    # counts of T6.9 are equal, but the one row is on B's port, so it matches no named entry: M23 with K 2 (the
    # `Chassis id:` lines) and J 1 (entry B, read with no row). In neighbors() M25 and no LLDP neighbour; never a row
    # with R2 on Eth1/2. The CDP neighbour (the CDP answer of nxl-x16) is kept. A snapshot on nxos reads CDP only (the
    # golden record of `snapshot nxl-x16`), so the case goes through neighbors() and topology (confirmed).
    got = shape_neighbors(neighbors(dev(name)))
    assert got == [[name, "Eth1/1", "SW1", "Ethernet1/1", "N9K-C93180YC-EX", "198.51.100.11", "cdp"]]
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", name, m23_first(name, LLDP, 2, 1))]


def test_X111_in_topology_no_link_to_R2(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R1, X111, 1a-7: in topology the device keeps the links of its CDP answer only; no link to R2.
    t = shape_topology(topology([dev("nxl-x111")], parallel=1))
    assert t["failed"] == []
    assert all("R2" not in (k[0], k[2]) for k in t["links"])
    assert any("SW1" in (k[0], k[2]) for k in t["links"])


def test_X112_ios_lldp_entry_with_no_local_intf_is_M23(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R2 (built: the as-built paragraph of 91.5 says the neutral run refused no saved answer), X112: two
    # `Chassis id:` lines and one `Local Intf:` line (the second entry has none). K is the larger count, 2; J the
    # rows with a local port, at most the `Chassis id:` lines, 1 (the first entry). M23, so in neighbors() M25 and
    # no LLDP neighbour (the CDP answer has none).
    assert shape_neighbors(neighbors(dev("lldp-x112"))) == []
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", "lldp-x112", m23_first("lldp-x112", LLDP, 2, 1))]


def _ios_lldp_m24(replay: Path, capsys: pytest.CaptureFixture[str], name: str, line: str) -> None:
    assert shape_neighbors(neighbors(dev(name))) == []
    why = m24_first(name, LLDP, "access-sw3", line_of(name, LLDP, line), line)
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", name, why)]


def test_X114_ios_lldp_oid_followed_by_ip_line_is_M24_on_the_oid_line(replay: Path,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R4, X114, T6.7: `OID:` followed by an `IP:` line: M24 naming the `OID:` line (its number and text), not the
    # line under it.
    _ios_lldp_m24(replay, capsys, "lldp-x114", "    OID:")


def test_X115_ios_lldp_oid_last_line_of_the_answer_is_M24(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R4, X115, T6.7: `OID:` as the last line of the answer: M24 naming it.
    assert answer("lldp-x115", LLDP).splitlines()[-1] == "    OID:"
    _ios_lldp_m24(replay, capsys, "lldp-x115", "    OID:")


def m23a(d: str, c: str, n: int, j: int) -> str:
    return (f"{d} answered '{c}' with a list that said {n} interfaces, and the known layout read {j} of them. A list "
            f"read from it could lack interfaces, so no list is given. The whole answer is the .text of "
            f"s.show(\"{c}\") on a session from ssh(d).")


@pytest.mark.parametrize("name,n,read", [("wlc-x113a", 2, 1), ("wlc-x113b", 3, 0)])
def test_X113_aireos_count_line_not_equal_to_the_rows_is_M23a(replay: Path, name: str, n: int, read: int) -> None:
    # 91.5 R3, X113, PF85: `Number of Interfaces.......................... N` with N not the number of rows: M23a
    # with the suffixes of G6. wlc-x113a: count 2, one row; wlc-x113b: count 3, the header and no row.
    text = fails(lambda: snapshot(dev(name)))
    assert text == in_snapshot(m23a(name, WLC_IFB, n, read), replay, name, WLC_IFB)


def test_X113_aireos_count_equal_reads_as_golden(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R3, X113: the count equal to the rows (3): read as the golden.
    assert shape_snapshot(snapshot(dev("wlc-clean"))) == golden_result("snapshot wlc-clean")
    assert capsys.readouterr().err == ""


def test_review_nxos_unnumbered_with_text_after_the_state_words_is_M21(replay: Path) -> None:
    # 1a-2 (the line must end after `admin-up` or `admin-down`), T6.2: the line is M21; the bracket line under it
    # does not follow a line of the right form, so it is an M21 line too: `, and 1 more`.
    line = "mti6                 unnumbered      protocol-up/link-up/admin-up  shut"
    text = fails(lambda: snapshot(dev("nx-x6e")))
    assert text == in_snapshot(m21("nx-x6e", IFB, line_of("nx-x6e", IFB, line), line, ", and 1 more"),
                               replay, "nx-x6e", IFB)


def test_review_nxos_bracket_with_a_space_is_M21_on_both_lines(replay: Path) -> None:
    # T6.4: `(loop back0)` under an unnumbered line of the right form: both lines M21, the `unnumbered` line named,
    # `, and 1 more`.
    line = "mti6                 unnumbered      protocol-up/link-up/admin-up"
    text = fails(lambda: snapshot(dev("nx-x6f")))
    assert text == in_snapshot(m21("nx-x6f", IFB, line_of("nx-x6f", IFB, line), line, ", and 1 more"),
                               replay, "nx-x6f", IFB)


def test_review_nxos_vrf_line_and_header_no_row_is_an_empty_list(replay: Path,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    # T3: an answer with the header and no row is read: an empty list, not an error. The rest as nx-clean.
    s = snapshot(dev("nx-hdr"))
    assert rows(s.interfaces) == []
    assert rows(s.neighbors) == golden_result("snapshot nx-clean")["neighbors"]
    assert [r[1:3] for r in record()] == [r[1:3] for r in golden_record("snapshot nx-clean", replay)]
    assert capsys.readouterr().err == ""


def test_review_nxos_cdp_other_line_is_M24(replay: Path) -> None:
    # T4 (`Other:` for LLDP on ios and iosxe only, not for NX-OS), 1a-5: in an NX-OS CDP `Mgmt address(es)` block,
    # M24. T6.17: NAME is the text after `Device ID:`.
    line = "    Other: 00 11 22 33 FF 44 55"
    n = line_of("nxc-other", CDP, line)
    text = fails(lambda: snapshot(dev("nxc-other")))
    assert text == in_snapshot(m24("nxc-other", CDP, "SW1(FOC12345678)", n, line), replay, "nxc-other", CDP)


def test_review_cdp_interface_line_with_empty_port_id_is_M23(replay: Path) -> None:
    # 1a-4, T6.9: every row must have a local port and a neighbour port; the first entry's `Interface:` line has an
    # empty Port ID. K = 2 `Device ID:` lines, J = 1 row with both ports.
    text = fails(lambda: snapshot(dev("cdp-noportid")))
    assert text == in_snapshot(m23("cdp-noportid", CDP, 2, 1), replay, "cdp-noportid", CDP)


def test_review_ios_load_for_after_the_rows_is_M20(replay: Path) -> None:
    # 1a-1: `Load for ...` is a known line before the first row only; after the rows it is M20, the line named (the
    # second `Load for` line of the answer), no MORE.
    line = "Load for five secs: 2%/0%; one minute: 3%; five minutes: 3%"
    n = line_of("if-loadafter", IFB, line, nth=2)
    assert n == 10
    text = fails(lambda: snapshot(dev("if-loadafter")))
    assert text == in_snapshot(m20("if-loadafter", IFB, n, line), replay, "if-loadafter", IFB)


# --- 91.5 R7, X116: a line end of `\r+\n` in a neighbour answer ---------------------------------------------------
# The answers are cdp-v6after's (IPv4 line, then IPv6 line, in `Entry address(es)`), written as bytes: cdp-x116 ends
# the `IP address:` line with CR CR LF; cdp-x116b puts a real blank line between the two address lines.

V6LINE = "  IPv6 address: FE80::2  (link-local)"


def raw_answer(name: str, command: str) -> bytes:
    return (ADDED_DIR / name / f"{slug(command)}.txt").read_bytes()


def test_X116_cr_cr_lf_is_one_line_end(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R7, X116: in the whole-check of a neighbour answer, `\r+\n` is one line end and never makes a blank line,
    # so the IPv6 line stays in its block: the same rows as the same answer with clean line ends, no warning.
    raw = raw_answer("cdp-x116", CDP)
    assert b"  IP address: 192.0.2.2\r\r\n" + V6LINE.encode() + b"\n" in raw  # the bytes are really there
    assert raw.replace(b"\r", b"") == (GOLDEN_DIR / "answers" / "cdp-v6after" / f"{slug(CDP)}.txt").read_bytes()
    assert shape_snapshot(snapshot(dev("cdp-x116"))) == golden_result("snapshot cdp-v6after")
    want = [["cdp-x116", *n[1:]] for n in golden_result("neighbors cdp-v6after")]
    assert shape_neighbors(neighbors(dev("cdp-x116"))) == want
    assert no_m35(capsys.readouterr().err) == ""  # changed 2026-12-14 (91.10 1f-5): M35 under a 0.3.0 folder


def test_X116_real_blank_line_still_ends_the_block(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R7, X116, PF86 (the normalising swallows blank lines): a real blank line between the two address lines
    # still ends the block; the IPv6 line is then an address line outside a block (T6.5): M24 naming it, and in
    # neighbors() M25 and no CDP neighbour.
    assert b"  IP address: 192.0.2.2\n\n" + V6LINE.encode() + b"\n" in raw_answer("cdp-x116b", CDP)
    n = line_of("cdp-x116b", CDP, V6LINE)
    text = fails(lambda: snapshot(dev("cdp-x116b")))
    assert text == in_snapshot(m24("cdp-x116b", CDP, "access-sw2.example.net", n, V6LINE), replay, "cdp-x116b", CDP)
    capsys.readouterr()
    got = shape_neighbors(neighbors(dev("cdp-x116b")))
    assert all(g[6] == "lldp" for g in got)
    why = m24_first("cdp-x116b", CDP, "access-sw2.example.net", n, V6LINE)
    assert capsys.readouterr().err.splitlines() == [m25("CDP", "cdp-x116b", why)]


# --- 91.5 R1 (order, two ports), R9 (X118) and R8 (line ends of a replay file) ---------------------------------------
# The answers are written as exact bytes by a script kept outside the repository. NX-OS LLDP goes through neighbors()
# and topology (a snapshot on nxos reads CDP only).

M23_FIRST = re.compile(r"^(?P<d>\S+) answered '(?P<c>[^']+)' with (?P<k>\d+) neighbour entries, and the known layout "
                       r"read (?P<j>\d+) of them\.$")


def m25_m23_counts(err: str, protocol: str, d: str, c: str) -> tuple[int, int]:
    """The one M25 line of `err` whose WHY is the first sentence of M23; gives K and J."""
    lines = err.splitlines()
    assert len(lines) == 1, lines
    head = f"neighbors(): the {protocol} answer of {d} could not be read whole: "
    tail = " It gives no neighbours."
    assert lines[0].startswith(head) and lines[0].endswith(tail), lines[0]
    m = M23_FIRST.match(lines[0][len(head):-len(tail)])
    assert m is not None, lines[0]
    assert (m["d"], m["c"]) == (d, c)
    return int(m["k"]), int(m["j"])


NX_CDP_ROW = ["Eth1/1", "SW1", "Ethernet1/1", "N9K-C93180YC-EX", "198.51.100.11", "cdp"]  # the CDP answer of nxl-x16


@pytest.mark.parametrize("name", ["nxl-x118", "nxl-x118b"])
def test_X118_nxos_lldp_row_with_the_port_id_of_another_entry_is_M23(replay: Path,
                                                                    capsys: pytest.CaptureFixture[str],
                                                                    name: str) -> None:
    # 91.5 R9, X118: entry A (RA, Local Port id Eth1/1, Port id Ethernet1/9, no `Vlan ID:` line) and entry B (no
    # name; nxl-x118b `not advertised`; Local Port id Eth1/1, Port id Ethernet1/20, its own chassis, `Vlan ID: 1`).
    # R1 alone passes (the row is on A's local port); R9: the row's neighbour port is not A's Port id: M23, so in
    # neighbors() M25 and no LLDP neighbour. The CDP neighbour is kept.
    got = shape_neighbors(neighbors(dev(name)))
    assert got == [[name, *NX_CDP_ROW]]
    k, j = m25_m23_counts(capsys.readouterr().err, "LLDP", name, LLDP)
    assert k == 2  # R1, R9: K is the count of `Chassis id:` lines
    # READING: R9 was not in DESIGN.md when this was written; "same K and J rule as R1" would give J 1 (entry B, read
    # with no row; the one row matches no named entry). Only J != K is checked.
    assert j != k


def test_X118_in_topology_no_link_to_RA(replay: Path) -> None:
    # 91.5 R9, X118: no link to RA on Eth1/1 with the remote port Ethernet1/20 (nor any link to RA).
    t = shape_topology(topology([dev("nxl-x118")], parallel=1))
    assert t["failed"] == []
    assert all("RA" not in (k[0], k[2]) for k in t["links"])
    assert any("SW1" in (k[0], k[2]) for k in t["links"])


def test_R1_order_three_entries_is_M23_K3_J2(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R1: A (RA on Eth1/1, no `Vlan ID:`), B (nameless, Eth1/2), C (RC on Eth1/2). K 3 `Chassis id:` lines; J:
    # the rows that match a named entry in order (a row passes over named entries until one has its port) plus B,
    # read with no row: 2. M23; never a row RA on Eth1/2.
    got = shape_neighbors(neighbors(dev("nxl-x119")))
    assert got == [["nxl-x119", *NX_CDP_ROW]]
    assert capsys.readouterr().err.splitlines() == [m25("LLDP", "nxl-x119", m23_first("nxl-x119", LLDP, 3, 2))]


def test_R1_entry_with_two_local_port_lines_is_M23(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R1: "An entry with two `Local Port id:` lines of different text matches no row": K 1, J 0. M23.
    got = shape_neighbors(neighbors(dev("nxl-twoports")))
    assert got == [["nxl-twoports", *NX_CDP_ROW]]
    assert capsys.readouterr().err.splitlines() == [
        m25("LLDP", "nxl-twoports", m23_first("nxl-twoports", LLDP, 1, 0))]


def test_R8_replay_lines_ending_lf_cr_read_as_lf(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R8, X117, PF87: `\n\r` is one line end in a replay file: the CDP answer of cdp-x8 with every line end
    # `\n\r` gives the rows of cdp-x8 in snapshot and neighbors(), no warning.
    raw = raw_answer("cdp-nr", CDP)
    assert raw.count(b"\n\r") == raw.count(b"\n") > 0
    assert raw.replace(b"\n\r", b"\n") == (GOLDEN_DIR / "answers" / "cdp-x8" / f"{slug(CDP)}.txt").read_bytes()
    assert shape_snapshot(snapshot(dev("cdp-nr"))) == golden_result("snapshot cdp-x8")
    want = [["cdp-nr", *n[1:]] for n in golden_result("neighbors cdp-x8")]
    assert shape_neighbors(neighbors(dev("cdp-nr"))) == want
    assert no_m35(capsys.readouterr().err) == ""  # changed 2026-12-14 (91.10 1f-5): M35 under a 0.3.0 folder


def test_R8_ios_interface_list_with_cr_cr_lf_on_every_line(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R7, R8: the IOS-XE list of if-x1 saved with `\r\r\n` on every line gives the same list as with clean ends.
    raw = raw_answer("if-crcr", IFB)
    assert raw.count(b"\r\r\n") == raw.count(b"\n") > 0
    assert shape_snapshot(snapshot(dev("if-crcr"))) == golden_result("snapshot if-x1")
    assert no_m35(capsys.readouterr().err) == ""  # changed 2026-12-14 (91.10 1f-5): M35 under a 0.3.0 folder


def test_R8_nxos_unnumbered_pair_with_cr_cr_lf_on_every_line(replay: Path,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R7 (X116: an NX-OS unnumbered line that ends with `\r\r\n` gives the same rows), R8: the answer of nx-x6
    # with `\r\r\n` on every line gives the rows of X6.
    raw = raw_answer("nx-x6crcr", IFB)
    assert raw.count(b"\r\r\n") == raw.count(b"\n") > 0
    s = snapshot(dev("nx-x6crcr"))
    assert rows(s.interfaces) == [
        {"vrf": "default", "interface": "Vlan10", "ip_address": "192.0.2.10", "status": "admin-up",
         "link": "link-up", "proto": "protocol-up", "unnumbered": ""},
        {"vrf": "blue", "interface": "Vlan20", "ip_address": "203.0.113.10", "status": "admin-up",
         "link": "link-up", "proto": "protocol-up", "unnumbered": ""},
        {"vrf": "blue", "interface": "mti6", "ip_address": "", "status": "admin-up",
         "link": "link-up", "proto": "protocol-up", "unnumbered": "loopback0"},
        {"vrf": "blue", "interface": "Vlan30", "ip_address": "203.0.113.30", "status": "admin-down",
         "link": "link-down", "proto": "protocol-down", "unnumbered": ""},
    ]
    assert capsys.readouterr().err == ""


def test_R8_crlf_blank_line_still_ends_the_block(replay: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 91.5 R7, R8, PF86: `\r\n\r\n` (a real blank line in CRLF form) between the two address lines still ends the
    # block: M24 naming the IPv6 line (line numbers count line feeds), and in neighbors() M25, no CDP neighbour.
    raw = raw_answer("cdp-crlfblank", CDP)
    assert b"  IP address: 192.0.2.2\r\n\r\n" + V6LINE.encode() + b"\n" in raw
    n = line_of("cdp-crlfblank", CDP, V6LINE)
    assert n == 6
    text = fails(lambda: snapshot(dev("cdp-crlfblank")))
    assert text == in_snapshot(m24("cdp-crlfblank", CDP, "access-sw2.example.net", n, V6LINE), replay,
                               "cdp-crlfblank", CDP)
    capsys.readouterr()
    assert all(g[6] == "lldp" for g in shape_neighbors(neighbors(dev("cdp-crlfblank"))))
    why = m24_first("cdp-crlfblank", CDP, "access-sw2.example.net", n, V6LINE)
    assert capsys.readouterr().err.splitlines() == [m25("CDP", "cdp-crlfblank", why)]
