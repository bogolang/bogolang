"""Step 1d-b of 0.4.0: the list of IPv6 interfaces of ios and iosxe, its merge with the IPv4 list, and the Junos
column ipv6_address (DESIGN.md 91.10 section 4.2, with V19a and V19b; cases X131 to X137 and X184). Saved answers only
(replay); nothing connects. The lab answers are those of tests/ipv6_lab and tests/routes6_golden/lab."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device, Output, _ipv6_interface_rows
from bogolang.net import IP
from bogolang.snapshot import snapshot

HERE = Path(__file__).parent
LAB = HERE / "ipv6_lab"
R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
C6 = "show ipv6 interface brief"
C4 = "show ip interface brief"
U14 = f"line {{n}} of the answer to '{C6}' is a line Bogolang does not read in a list of IPv6 interfaces: '{{line}}'"


def read(text: str, platform: str = "iosxe") -> tuple[list[dict[str, str]], str]:
    rows, why = _ipv6_interface_rows(Output(text, C6, Device(name="R1", ip=IP("192.0.2.1"), platform=platform)))
    return [{c: r[c] for c in r.columns} for r in rows], why


def lab(*parts: str) -> str:
    return LAB.joinpath(*parts).read_bytes().decode("ascii")


# --- the reader -------------------------------------------------------------------------------------------

LAB_R1 = [("Ethernet0/0", ""), ("Ethernet0/1", "FE80::A8BB:CCFF:FE00:110 2001:DB8:0:A::1"),
          ("Ethernet0/1.100", "FE80::AAAA:BBBB:CCCC:1 2001:DB8:0:B100::1"), ("Ethernet0/2", "FE80::1 2001:DB8:0:B::1"),
          ("Ethernet0/3", "FE80::A8BB:CCFF:FE00:130 2001:DB8:0:100:A8BB:CCFF:FE00:130"),
          ("Loopback0", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FE::1 2001:DB8:0:FF::1"),
          ("Loopback2", "FE80::A8BB:CCFF:FE00:100"), ("Loopback3", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FD::1")]


def test_x131_lab_form_of_r1() -> None:
    rows, why = read(lab("R1", "show_ipv6_interface_brief.txt"))
    assert why == "" and [(r["interface"], r["ipv6_address"]) for r in rows] == LAB_R1
    assert all(list(r) == ["interface", "ipv6_address"] for r in rows)


def test_v19a_lab_file_with_up_down_read_whole() -> None:
    # V19a (D77): the copied file, ten rows in order; Tunnel61 [up/down] with its link-local address alone
    rows, why = read(lab("vrf6", "R1", "show_ipv6_interface_brief.txt"))
    assert why == ""
    assert [(r["interface"], r["ipv6_address"]) for r in rows] == LAB_R1 + [
        ("Loopback61", "FE80::A8BB:CCFF:FE00:100 2001:DB8:61::1"), ("Tunnel61", "FE80::A8BB:CCFF:FE00:100")]
    assert lab("vrf6", "R1", "show_ipv6_interface_brief.txt").split("\r\n")[26] == "Tunnel61               [up/down]"


V19B = [("Ethernet0/0", ""), ("Ethernet0/1", "FE80::A8BB:CCFF:FE00:110 2001:DB8:0:A::1"),
        ("Ethernet0/1.100", "FE80::AAAA:BBBB:CCCC:1 2001:DB8:0:B100::1"), ("Ethernet0/2", "FE80::1 2001:DB8:0:B::1"),
        ("Ethernet0/3", "FE80::A8BB:CCFF:FE00:130 2001:DB8:0:100:A8BB:CCFF:FE00:130"),
        ("BDI61", "FE80::A8BB:CCFF:FE80:1FF 2001:DB8:61::1"),
        ("Loopback0", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FE::1 2001:DB8:0:FF::1"),
        ("Loopback2", "FE80::A8BB:CCFF:FE00:100"), ("Loopback3", "FE80::A8BB:CCFF:FE00:100 2001:DB8:0:FD::1"),
        ("Virtual-Access1", ""), ("Virtual-Template61", "")]


def test_v19b_lab_file_with_down_down_read_whole() -> None:
    # 2026-12-15, V19b (ruled by the orchestrator, reversible by the owner): the copied file, eleven rows in order;
    # three interfaces [down/down], one with addresses (BDI61), two unassigned
    text = lab("vrf6", "R1", "show_ipv6_interface_brief_v19b.txt")
    rows, why = read(text)
    assert why == "" and [(r["interface"], r["ipv6_address"]) for r in rows] == V19B
    states = re.findall(r"^(\S+)\s+\[([^\]]*)\]", text, re.M)
    assert [n for n, s in states if s == "down/down"] == ["BDI61", "Virtual-Access1", "Virtual-Template61"]
    assert sorted({s for _, s in states}) == ["administratively down/down", "down/down", "up/up"]


def test_v19b_down_down_made_up() -> None:
    # V19b: [down/down] read, with addresses and with unassigned, between other interfaces
    text = ("Ethernet0/0            [up/up]\n    FE80::1\nTunnel5                [down/down]\n    FE80::5\n"
            "    2001:DB8::5\nVlan9                  [down/down]\n    unassigned\n")
    assert read(text) == ([{"interface": "Ethernet0/0", "ipv6_address": "FE80::1"},
                           {"interface": "Tunnel5", "ipv6_address": "FE80::5 2001:DB8::5"},
                           {"interface": "Vlan9", "ipv6_address": ""}], "")


@pytest.mark.parametrize("state", ["Down/Down", "DOWN/DOWN", "down/down ", " down/down", "down/downx", "down",
                                   "down/down/down", "down /down", "administratively down/down/down", "up/up/down"])
def test_v19b_any_other_word_in_the_brackets_is_still_u14(state: str) -> None:
    # V19b adds one exact pair; every other bracket text stays U14, as before
    line = f"Ethernet0/0            [{state}]"
    assert read(f"{line}\n    FE80::1\n") == ([], U14.format(n=1, line=line.rstrip()) + ", and 1 more")


def test_x132_device_look_shape_all_unassigned() -> None:
    text = "".join(f"{n:<23}[{s}]\r\n    unassigned\r\n" for n, s in
                   [("GigabitEthernet1/0/1", "up/up"), ("Vlan1", "administratively down/down"), ("Vlan10", "up/up")])
    rows, why = read(text)
    assert why == "" and [r["ipv6_address"] for r in rows] == ["", "", ""]


GOOD = "Ethernet0/0            [up/up]\n    unassigned\nEthernet0/1            [up/up]\n    FE80::1\n    2001:DB8::1\n"


@pytest.mark.parametrize("state", ["up/up", "up/down", "down/down", "administratively down/down"])  # down/down: V19b
def test_x135_states_read(state: str) -> None:
    rows, why = read(f"Tunnel1                [{state}]\n    FE80::1\n")
    assert why == "" and rows == [{"interface": "Tunnel1", "ipv6_address": "FE80::1"}]


@pytest.mark.parametrize("text, n, line, more", [
    # an unknown line between two interfaces, and a second one (MORE)
    ("Ethernet0/0            [up/up]\n    unassigned\nsomething\nEthernet0/1            [up/up]\n    FE80::1\nmore\n",
     3, "something", ", and 1 more"),
    ("    FE80::1\nEthernet0/0            [up/up]\n    FE80::1\n", 1, "    FE80::1", ""),  # an address with no interface
    # 2026-12-14, ruling READING5 (reversible by the owner): unassigned beside an address, or twice, breaks "exactly
    # one V20 line, or one V21 line or more" (91.10 4.2 Checks): U14 on the interface line, the block not read
    ("Ethernet0/0            [up/up]\n    unassigned\n    FE80::1\n", 1, "Ethernet0/0            [up/up]", ""),
    ("Ethernet0/0            [up/up]\n    FE80::1\n    unassigned\n", 1, "Ethernet0/0            [up/up]", ""),
    ("Ethernet0/0            [up/up]\n    unassigned\n    unassigned\n", 1, "Ethernet0/0            [up/up]", ""),
    ("Ethernet0/0            [up/up]\nEthernet0/1            [up/up]\n    FE80::1\n", 1, "Ethernet0/0            [up/up]",
     ""),  # an interface with nothing under it
    ("Ethernet0/0            [down/up]\n    FE80::1\n", 1, "Ethernet0/0            [down/up]", ", and 1 more"),
    ("Ethernet0/0            [administratively down/up]\n    FE80::1\n", 1,
     "Ethernet0/0            [administratively down/up]", ", and 1 more"),
    ("Ethernet0/0            [deleted]\n    FE80::1\n", 1, "Ethernet0/0            [deleted]", ", and 1 more"),
    # 2026-12-15, V19b (ruled by the orchestrator, reversible by the owner): [down/down] is read now (see
    # test_x135_states_read); this case, U14 for it by P11, became [testing], a state still refused
    ("Ethernet0/0            [testing]\n    FE80::1\n", 1, "Ethernet0/0            [testing]", ", and 1 more"),
    ("Ethernet0/0            [up/up]\n    FE80::1, subnet is 2001:DB8::/64\n", 1, "Ethernet0/0            [up/up]",
     ", and 1 more"),
    # 2026-12-14, fix round, ruling R3 (reversible by the owner): a D55 line, a hex line IP() does not read, and the
    # second line of the same interface end their block; an address line after each counts in MORE
    ("Ethernet0/0            [up/up]\n    2001:DB8::1\n    FE80::1\n", 2, "    2001:DB8::1", ", and 1 more"),  # D55
    ("Ethernet0/0            [up/up]\n   FE80::1\n", 1, "Ethernet0/0            [up/up]", ", and 1 more"),  # 3 spaces
    ("Ethernet0/0            [up/up]\n    FE80::1%Ethernet0/1\n", 1, "Ethernet0/0            [up/up]", ", and 1 more"),
    ("Ethernet0/0            [up/up]\n    192.0.2.1\n", 1, "Ethernet0/0            [up/up]", ", and 1 more"),  # IPv4
    ("Ethernet0/0            [up/up]\n    FE80::1\n    FFFF\n", 3, "    FFFF", ""),  # hex IP() does not read
    ("Ethernet0/0            [up/up]\n    FE80::1\nEthernet0/0            [up/up]\n    FE80::2\n", 3,
     "Ethernet0/0            [up/up]", ", and 1 more"),  # the same interface twice (R3)
    ("Te1/0/1                [up/up]\n    FE80::1\nTenGigabitEthernet1/0/1 [up/up]\n    FE80::2\n", 3,
     "TenGigabitEthernet1/0/1 [up/up]", ", and 1 more"),  # the same interface by Intf (D44, D56; R3)
    ("Ethernet0/0            [up/up]\n    FE80::1\nLoad for five secs: 1%/0%; one minute: 1%\n", 3,
     "Load for five secs: 1%/0%; one minute: 1%", ""),  # X184: V18 after the first interface line
], ids=["unknown-more", "no-interface", "unassigned-then-address", "address-then-unassigned", "unassigned-twice",
        "nothing-under", "down-up", "admin-down-up", "deleted", "testing", "subnet-tail", "global-first",
        "three-spaces", "zone", "ipv4", "not-ip", "twice", "twice-by-intf", "load-after"])
def test_x135_u14(text: str, n: int, line: str, more: str) -> None:
    # a line under an interface that is not a V20 or V21 line leaves the interface with nothing under it: the
    # interface line fails first, and the line itself is counted in MORE (as-built point B1)
    assert read(text) == ([], U14.format(n=n, line=line) + more)


def test_x137_name_of_23_characters() -> None:
    name = "GigabitEthernet1/0/1.99"
    assert len(name) == 23
    assert read(f"{name} [up/up]\n    FE80::1\n")[0] == [{"interface": name, "ipv6_address": "FE80::1"}]
    assert read(f"{name}[up/up]\n    FE80::1\n") == ([], U14.format(n=1, line=f"{name}[up/up]") + ", and 1 more")


def test_x136_empty_and_said_and_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert read("") == ([], f"the answer to '{C6}' was empty")
    assert read(" \n\t\n") == ([], f"the answer to '{C6}' was empty")
    said = "Load for five secs: 1%/0%; one minute: 1%\nTime source is NTP, 09:00:00.000 WAT Mon Dec 14 2026\n"
    assert read(said) == ([], f"the answer to '{C6}' holds no interface; it said: 'Load for five secs: 1%/0%; one "
                              "minute: 1%'")
    assert read("                   ^\n% Invalid input detected at '^' marker.\n") == (
        [], f"the device refused '{C6}': % Invalid input detected at '^' marker")
    log = "*Dec 14 09:00:00.000: %LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up"
    rows, why = read(GOOD.replace("    FE80::1\n", f"    FE80::1\n{log}\n"))
    assert why == "" and len(rows) == 2 and rows[1]["ipv6_address"] == "FE80::1 2001:DB8::1"
    assert capsys.readouterr().err == (f"warning: R1 printed a log message inside its answer to '{C6}', line 5; it is "
                                       f"not part of the table: '{log}'\n")


def test_x184_before_lines_blank_and_log_lines() -> None:
    log = "*Dec 14 09:00:00.000: %LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up"
    text = ("Load for five secs: 1%/0%; one minute: 1%\nTime source is NTP, 09:00:00.000 WAT Mon Dec 14 2026\n"
            f"Ethernet0/1            [up/up]\n\n{log}\n \t\n    FE80::1\n    2001:DB8::1\n")
    assert read(text) == ([{"interface": "Ethernet0/1", "ipv6_address": "FE80::1 2001:DB8::1"}], "")


def test_u14_and_u15_tail_under_replay(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    tail = f"; under --replay this answer is the saved file {tmp_path / 'R1' / 'show_ipv6_interface_brief.txt'}"
    assert read("") == ([], f"the answer to '{C6}' was empty{tail}")
    assert read("x\n")[1] == U14.format(n=1, line="x") + tail


def test_the_reader_never_raises_on_a_line_end_mix() -> None:
    # line ends as a live session gives them (91.7 ruling B3): \r\r\n is one line end
    rows, why = read(GOOD.replace("\n", "\r\r\n"))
    assert why == "" and len(rows) == 2


# 2026-12-14, fix round (the orchestrator's rulings R2, R3, R5; reversible by the owner)

@pytest.mark.parametrize("text, n, line, more", [
    # R3: a hex line IP() does not read ends its block (the reviewer's example)
    ("Gi1                    [up/up]\n    FE80::1\n    BEEF\n    2001:DB8::1\n", 3, "    BEEF", ", and 1 more"),
    # R3: a D55 line ends its block, every address line after it counts
    ("Gi1                    [up/up]\n    2001:DB8::1\n    FE80::1\n    FE80::2\n", 2, "    2001:DB8::1", ", and 2 more"),
    # R3: the second line of the same interface ends its block, also before unassigned
    ("Gi1                    [up/up]\n    FE80::1\nGi1                    [up/up]\n    unassigned\n", 3,
     "Gi1                    [up/up]", ", and 1 more"),
    # READING5 stays: the lines of a block made unreadable by a second V20 or V21 line are not counted
    ("Gi1                    [up/up]\n    unassigned\n    FE80::1\n    FE80::2\n", 1, "Gi1                    [up/up]", ""),
    ("Gi1                    [up/up]\n    FE80::1\n    unassigned\n    FE80::2\n", 1, "Gi1                    [up/up]", ""),
], ids=["not-ip-then-address", "global-first-then-two", "twice-then-unassigned", "reading5-stays",
        "reading5-stays-unassigned-second"])
def test_r3_a_line_not_read_ends_its_block(text: str, n: int, line: str, more: str) -> None:
    assert read(text) == ([], U14.format(n=n, line=line) + more)


def test_b2_the_line_quoted_is_cut_at_120() -> None:
    assert read("x" * 130 + "\n") == ([], U14.format(n=1, line="x" * 120 + "..."))
    assert read("y" * 100 + "\n") == ([], U14.format(n=1, line="y" * 100))


@pytest.mark.parametrize("under", ["    FE80::1%1", "      unassigned", "\tunassigned", "  unassigned"])
def test_v20_v21_no_zone_and_four_spaces_only(under: str) -> None:
    # V21 admits no zone (IP() reads FE80::1%1); V20 is four spaces exactly
    assert read(f"Gi1                    [up/up]\n{under}\n") == (
        [], U14.format(n=1, line="Gi1                    [up/up]") + ", and 1 more")


def test_d56_names_intf_cannot_read_are_compared_by_exact_text() -> None:
    assert read("x:y [up/up]\n    FE80::1\nx:y [up/up]\n    FE80::2\n") == (
        [], U14.format(n=3, line="x:y [up/up]") + ", and 1 more")  # the same text: the same interface
    for other in ("X:Y", "a:b"):  # case counts, and two other texts are two interfaces
        rows, why = read(f"x:y [up/up]\n    FE80::1\n{other} [up/up]\n    FE80::2\n")
        assert why == "" and [r["interface"] for r in rows] == ["x:y", other]


def test_r2_two_thousand_interfaces_read_fast() -> None:
    import time
    text = "".join(f"Vlan{k:<19}[up/up]\n    FE80::{k:x}\n" for k in range(1, 2001))
    start = time.perf_counter()
    rows, why = read(text)
    assert why == "" and len(rows) == 2000
    assert time.perf_counter() - start < 3.0  # generous: the reader takes a few hundredths of a second
    dup = text + "Vl2000                 [up/up]\n    FE80::1\n"  # the same interface as Vlan2000, by Intf
    assert read(dup)[1] == U14.format(n=4001, line="Vl2000                 [up/up]") + ", and 1 more"


# --- the merge, inside a snapshot (1f-a is its only user) -------------------------------------------------------

@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    shutil.copytree(LAB / "R1", tmp_path / "R1")
    for f in ("show_ip_route.txt", "show_ipv6_route.txt"):
        shutil.copy(HERE / "routes6_golden" / "lab" / "R1" / f, tmp_path / "R1" / f)
    return tmp_path


def put(folder: Path, command: str, text: str) -> None:
    (folder / "R1" / f"{device._slug(command)}.txt").write_bytes(text.encode("ascii"))


def test_x131_merge_in_a_snapshot(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = snapshot(R1)
    assert s.families == (4, 6) and capsys.readouterr().err == ""
    assert [(r["interface"], r["ipv6_address"]) for r in s.interfaces] == LAB_R1
    assert all(r.columns == ["interface", "ip_address", "status", "proto", "ipv6_address"] for r in s.interfaces)
    assert [(r["interface"], r["ip_address"]) for r in s.interfaces][1] == ("Ethernet0/1", "192.0.2.1")


def test_x133_merge_by_intf(folder: Path) -> None:
    v4 = lab("R1", "show_ip_interface_brief.txt").replace("Ethernet0/1.100        ", "Et0/1.100              ")
    put(folder, C4, v4)
    s = snapshot(R1)
    assert s.families == (4, 6)
    assert [(r["interface"], r["ipv6_address"]) for r in s.interfaces][2] == (
        "Et0/1.100", "FE80::AAAA:BBBB:CCCC:1 2001:DB8:0:B100::1")


def u16(name: str, first: str, second: str) -> str:
    return f"the interface '{name}' is in the answer to '{first}' and not in the answer to '{second}'"


def test_x134_u16_ipv4_row_missing(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    v4 = lab("R1", "show_ip_interface_brief.txt").replace(
        "Loopback2  ", "Loopback9  ", 1)  # the IPv4 list holds Loopback9, the IPv6 list Loopback2
    put(folder, C4, v4)
    s = snapshot(R1)
    assert s.families == (4,) and s.ipv6_unread == u16("Loopback9", C4, C6)
    assert all("ipv6_address" not in r.columns for r in s.interfaces)  # D35, PF60
    assert capsys.readouterr().err.count("the IPv6 part was not read") == 1


def test_x134_u16_ipv6_row_left(folder: Path) -> None:
    put(folder, C6, lab("R1", "show_ipv6_interface_brief.txt") + "Tunnel1                [up/up]\r\n    FE80::1\r\n")
    s = snapshot(R1)
    assert s.families == (4,) and s.ipv6_unread == u16("Tunnel1", C6, C4)


def test_x134_u16_two_ipv4_rows_one_ipv6_row(folder: Path) -> None:
    v4 = lab("R1", "show_ip_interface_brief.txt")
    first = v4.split("\r\n")
    # an IPv4 row Te1/0/1 and a row TenGigabitEthernet1/0/1; the IPv6 list holds one of them
    v4 = "\r\n".join(first[:2] + ["Te1/0/1                unassigned      YES unset  up                    up      ",
                                  "TenGigabitEthernet1/0/1 unassigned     YES unset  up                    up      "]
                     + first[2:])
    put(folder, C4, v4)
    put(folder, C6, "Te1/0/1                [up/up]\r\n    FE80::9\r\n" + lab("R1", "show_ipv6_interface_brief.txt"))
    s = snapshot(R1)
    assert s.ipv6_unread == u16("TenGigabitEthernet1/0/1", C4, C6)


def test_u14_inside_a_snapshot_is_the_reason_with_its_tail(folder: Path) -> None:
    # 2026-12-15, V19b (ruled by the orchestrator, reversible by the owner): [down/down] is read now; the refused
    # state of this case is [down/up]
    put(folder, C6, "Ethernet0/0            [down/up]\r\n    unassigned\r\n")
    s = snapshot(R1)
    assert s.families == (4,) and s.ipv6_unread == (
        U14.format(n=1, line="Ethernet0/0            [down/up]") + ", and 1 more"
        + f"; under --replay this answer is the saved file {folder / 'R1' / 'show_ipv6_interface_brief.txt'}")


# --- Junos: the column of junosxml.interface_rows ---------------------------------------------------------------

def test_junos_interface_rows_column() -> None:
    from bogolang import junosxml
    sw = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
    text = (HERE / "junos_real" / "show_interfaces_terse_display_xml.txt").read_bytes().decode("utf-8")
    rows = junosxml.interface_rows(Output(text, "show interfaces terse | display xml", sw))
    assert all(r.columns == ["interface", "ip_address", "status", "proto", "ipv6_address"] for r in rows)
    got = {r["interface"]: r["ipv6_address"] for r in rows}
    assert "fe80::5254:ff:fe12:bdfe/64 fec0::a:0:0:4/64" in got.values()  # F-B18, as Junos writes them
    physical = {r["interface"] for r in rows if "." not in r["interface"]}
    assert all(got[n] == "" for n in physical)
