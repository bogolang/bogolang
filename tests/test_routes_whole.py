"""Routes read whole or not at all (DESIGN.md 90.61): the builder's own tests, on saved answers
(replay). Nothing here opens a connection. Answers use the ranges kept for documents."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device, Output
from bogolang.net import IP, Net
from bogolang.routes import routes
from bogolang.snapshot import VrfError, snapshot

ROOT = Path(__file__).resolve().parent.parent

LEGEND = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       N1 - OSPF NSSA external type 1, N2 - OSPF NSSA external type 2
       E1 - OSPF external type 1, E2 - OSPF external type 2, m - OMP
       n - NAT, Ni - NAT inside, No - NAT outside, Nd - NAT DIA
       i - IS-IS, su - IS-IS summary, L1 - IS-IS level-1, L2 - IS-IS level-2
       ia - IS-IS inter area, * - candidate default, U - per-user static route
       H - NHRP, G - NHRP registered, g - NHRP registration summary
       o - ODR, P - periodic downloaded static route, l - LISP
       a - application route
       + - replicated route, % - next hop override, p - overrides from PfR
       & - replicated local route overrides by connected
"""
HEAD = LEGEND + "\nGateway of last resort is 192.0.2.1 to network 0.0.0.0\n\n"
BODY = """\
S*    0.0.0.0/0 [1/0] via 192.0.2.1
      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.0.2.0/24 is directly connected, GigabitEthernet0/0/0
L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0
      198.51.100.0/24 is variably subnetted, 4 subnets, 3 masks
O        198.51.100.0/26 [110/2] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0
                         [110/2] via 192.0.2.3, 3d04h, GigabitEthernet0/0/0
O E2     198.51.100.64/26
           [110/20] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0
i L2     198.51.100.128/26
           [115/20] via 192.0.2.4, 1d00h, GigabitEthernet0/0/0
B        198.51.100.192/27 is a summary, 1d00h, Null0
      203.0.113.0/26 is subnetted, 2 subnets
C        203.0.113.0 is directly connected, GigabitEthernet0/0/1
S        203.0.113.64 [1/0] via 192.0.2.5
"""
TABLE = HEAD + BODY
TAIL = (" A table read without it could lack routes, so no table is given. This version of Bogolang does not read "
        "this form of line. The whole answer is the .text of s.show(\"{}\") on a session from ssh(d).")
NXOS = """\
IP Route Table for VRF "default"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

0.0.0.0/0, ubest/mbest: 1/0
    *via 192.0.2.1, [1/0], 3w2d, static
198.51.100.0/24, ubest/mbest: 1/0
    *via 192.0.2.1, Eth1/1, [110/41], 1w2d, ospf-1, intra
"""
ASA = """\
Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP
       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area
       * - candidate default, U - per-user static route, o - ODR
       P - periodic downloaded static route, + - replicated route

Gateway of last resort is 198.51.100.1 to network 0.0.0.0

S*       0.0.0.0 0.0.0.0 [1/0] via 198.51.100.1, outside
C        192.0.2.0 255.255.255.0 is directly connected, inside
"""
JUNOS = """\
<rpc-reply xmlns:junos="http://xml.juniper.net/junos/26.2R1.7/junos">
<route-information>
<route-table><table-name>inet.0</table-name>
<rt><rt-destination>192.0.2.0/24</rt-destination><rt-entry><current-active/><protocol-name>Direct</protocol-name>
<nh><selected-next-hop/><via>ge-0/0/0.0</via></nh></rt-entry></rt>
{extra}
</route-table>
</route-information>
</rpc-reply>
"""
R1 = Device(name="R1", ip=IP("192.0.2.101"), platform="iosxe")
R2 = Device(name="R2", ip=IP("192.0.2.102"), platform="ios")
N1 = Device(name="N1", ip=IP("192.0.2.103"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.104"), platform="asa")
SW1 = Device(name="SW1", ip=IP("192.0.2.105"), platform="junos")
JUNOS_CMD = "show route active-path | display xml"


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("NTC_TEMPLATES_DIR", raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-08T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def _m33_u8(folder: Path, name: str = "R1") -> str:
    """DESIGN.md 91.2 section 10, item 6: a 0.3.0 replay folder gives the IPv4 table, U8 and M33 (step 1b)."""
    return (f"warning: {name}: the IPv6 routing table was not read: there is no saved answer for 'show ipv6 route' "
            f"under --replay (the file needed is {folder / name / 'show_ipv6_route.txt'}; save the answers again with "
            "--save-replay to see the IPv6 routes). The IPv4 table is given; an IPv6 lookup on it is an error.\n")


def _write(folder: Path, name: str, command: str, text: str) -> Path:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{device._slug(command)}.txt"
    f.write_bytes(text.encode("utf-8"))
    return f


def _refused(folder: Path, d: Device, command: str, text: str, msg: str, snap: bool = False) -> None:
    f = _write(folder, d.name, command, text)
    with pytest.raises(ValueError) as e:
        routes(d)
    assert type(e.value) is ValueError
    assert str(e.value) == msg + f" Under --replay this answer is the saved file {f}."


def _m(kind: str, d: str, c: str, n: int, line: str, more: str = "", rest: str = "") -> str:
    head = {"M1": "a line the known layout cannot read", "M2": "a route line the known layout reads only in part",
            "M3": "a network line that no route line follows", "M4": "a via line under no network",
            "M5": "a route that has no mask and no 'is subnetted' line above it",
            "M7": "a route whose network Bogolang cannot read as a subnet"}[kind]
    end = f" Its end '{rest}' is not read." if kind == "M2" else ""
    return f"{d} answered '{c}' with {head}, line {n}: '{line}'{more}.{end}" + TAIL.format(c)


def _n(text: str, line: str) -> int:
    all_lines = text.splitlines()
    return len(all_lines) - all_lines[::-1].index(line)  # the last line with this text


# --- K: the known lines, and the rows as today (P6, R10) ---------------------------------------

def test_full_table_rows_as_today(saved: Path) -> None:
    _write(saved, "R1", "show ip route", TABLE)
    t = routes(R1)
    assert [str(r) for r in t] == [
        "S 0.0.0.0/0 via 192.0.2.1", "C 192.0.2.0/24 is directly connected, GigabitEthernet0/0/0",
        "L 192.0.2.10/32 is directly connected, GigabitEthernet0/0/0",
        "O 198.51.100.0/26 via 192.0.2.2, GigabitEthernet0/0/0", "O 198.51.100.0/26 via 192.0.2.3, GigabitEthernet0/0/0",
        "O E2 198.51.100.64/26 via 192.0.2.2, GigabitEthernet0/0/0",
        "i L2 198.51.100.128/26 via 192.0.2.4, GigabitEthernet0/0/0",
        "B 198.51.100.192/27 discards the traffic, Null0",
        "C 203.0.113.0/26 is directly connected, GigabitEthernet0/0/1", "S 203.0.113.64/26 via 192.0.2.5"]
    out = Output(TABLE, "show ip route", R1)
    assert [repr(r) for r in device._route_rows(out)] == [repr(r) for r in out.table()]
    assert device.record()[0].ok


def test_code_unknown_letter_read(saved: Path) -> None:
    _write(saved, "R1", "show ip route", HEAD + "Z        198.51.100.0/24 [20/0] via 192.0.2.1, 1w2d\n")
    assert [r.protocol for r in routes(R1)] == ["Z"]


def test_spaces_at_the_end_read(saved: Path) -> None:
    _write(saved, "R1", "show ip route", HEAD + "B        198.51.100.0/24 [20/0] via 192.0.2.1, 1w2d   \n")
    assert len(routes(R1)) == 1


def test_timestamps_before_gateway(saved: Path) -> None:
    text = "Load for five secs: 1%/0%; one minute: 2%; five minutes: 2%\nTime source is NTP, 09:00:00.000 WAT Tue Dec 8 2026\n\n" + TABLE
    _write(saved, "R1", "show ip route", text)
    assert len(routes(R1)) == 10


def test_timestamp_after_gateway_unknown(saved: Path) -> None:
    line = "Load for five secs: 1%/0%; one minute: 2%; five minutes: 2%"
    text = TABLE + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, line), line))


# --- C1 / M1: unknown lines on ios and iosxe ------------------------------------------------------

def test_m1_flag_after_spaces(saved: Path) -> None:
    line = "B  +     198.51.100.64/26 [20/0] via 192.0.2.1, 1w2d"
    text = HEAD + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, line), line))


def test_m1_second_path_to_an_interface(saved: Path) -> None:
    line = "                is directly connected, Dialer1"
    text = HEAD + "S*       0.0.0.0/0 [1/0] via 192.0.2.1\n" + line + "\n"
    _refused(saved, R2, "show ip route", text, _m("M1", "R2", "show ip route", _n(text, line), line.rstrip()))


def test_m1_more_counts_other_lines(saved: Path) -> None:
    lines = ["B  +     198.51.100.64/26 [20/0] via 192.0.2.1, 1w2d", "--More--", "O   %    203.0.113.0/24 [110/1001] via 192.0.2.5, 01:02:03, Tunnel0"]
    text = HEAD + "\n".join(lines) + "\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, lines[0]), lines[0], ", and 2 more"))


def test_m1_refusal_in_the_middle(saved: Path) -> None:
    line = "% Invalid input detected at '^' marker."
    text = TABLE + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, line), line))


def test_m1_routes_with_no_gateway_line(saved: Path) -> None:
    line = "S*    0.0.0.0/0 [1/0] via 192.0.2.1"
    text = LEGEND + "\n" + BODY
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, line), line, f", and {len(BODY.splitlines()) - 1} more"))


def test_m1_second_table(saved: Path) -> None:
    text = TABLE + "\nRouting Table: BLUE\n" + LEGEND + "\nGateway of last resort is not set\n\n"
    n = len(TABLE.splitlines()) + 3
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", n, "Codes: L - local, C - connected, "
                                                  "S - static, R - RIP, M - mobile, B - BGP", f", and {len(LEGEND.splitlines())} more"))


def test_m1_line_cut_and_kept_spaces(saved: Path) -> None:
    long = "    " + "x" * 146
    text = HEAD + long + "\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, long), long[:120] + "..."))


def test_line_numbers_as_splitlines(saved: Path) -> None:
    line = "B  +     198.51.100.64/26 [20/0] via 192.0.2.1, 1w2d"
    text = (HEAD + "C        192.0.2.0/24 is directly\rconnected, Gi0/0/0\n" + line + "\n").replace("\n", "\r\n")
    n = text.splitlines().index(line) + 1
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", n - 2, "C        192.0.2.0/24 is directly",
                                                  ", and 2 more", "is directly"))


# --- C2 to C5 ------------------------------------------------------------------------------------

def test_m2_ipv6_next_hop(saved: Path) -> None:
    line = "B        198.51.100.0/24 [20/0] via 2001:DB8::1, 1d00h"
    text = HEAD + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", _n(text, line), line,
                                                  rest="[20/0] via 2001:DB8::1, 1d00h"))


def test_m2_line_cut_before_its_via(saved: Path) -> None:
    line = "B        198.51.100.0/26 [20/0]"
    text = HEAD + line + "\n via 192.0.2.1, 1w2d\n"
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", _n(text, line), line, ", and 1 more",
                                                  rest="[20/0]"))


def test_m2_next_hop_vrf_maskless(saved: Path) -> None:
    line = "B        203.0.113.0 [20/0] via 192.0.2.1 (red), 1w2d"
    text = HEAD + "      203.0.113.0/24 is subnetted, 1 subnets\n" + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", _n(text, line), line,
                                                  rest="(red), 1w2d"))


def test_m2_rest_cut_at_60(saved: Path) -> None:
    rest = "(" + "y" * 30 + " " + "y" * 40 + ")"
    line = "B        198.51.100.0/24 [20/0] via 192.0.2.1 " + rest
    text = HEAD + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", _n(text, line), line,
                                                  rest=rest[:60] + "..."))


def test_m3_network_alone(saved: Path) -> None:
    line = "O E2     198.51.100.64/26"
    for text in (HEAD + line + "\nS        203.0.113.0/24 [1/0] via 192.0.2.5\n", HEAD + line + "\n"):
        _refused(saved, R1, "show ip route", text, _m("M3", "R1", "show ip route", _n(text, line), line))


def test_m4_via_under_no_network(saved: Path) -> None:
    via = "           [110/20] via 192.0.2.2, 3d04h, GigabitEthernet0/0/0"
    for text in (HEAD + via + "\n", HEAD + "      198.51.100.0/24 is subnetted, 1 subnets\n" + via + "\n",
                 TABLE + "      198.51.100.0/24 is subnetted, 1 subnets\n" + via + "\n"):
        _refused(saved, R1, "show ip route", text, _m("M4", "R1", "show ip route", _n(text, via), via))


def test_m5_mask_from_another_route(saved: Path) -> None:
    line = "C        203.0.113.0 is directly connected, GigabitEthernet0/0/1"
    for text in (HEAD + "L        192.0.2.10/32 is directly connected, GigabitEthernet0/0/0\n" + line + "\n",
                 HEAD + line + "\n"):
        _refused(saved, R1, "show ip route", text, _m("M5", "R1", "show ip route", _n(text, line), line))


def test_maskless_under_header_read(saved: Path) -> None:
    _write(saved, "R1", "show ip route", TABLE)
    assert routes(R1).routes[-1].net == Net("203.0.113.64/26")


# --- C6, K9 ----------------------------------------------------------------------------------------

def test_m6_not_whole(saved: Path) -> None:
    m6 = ("R1 did not answer 'show ip route' with a whole routing table: it holds no line 'Gateway of last resort', "
          "and it is not the answer of a device with no IP routing. {} A table read from it could lack routes, so "
          "no table is given. Read it again.")
    _refused(saved, R1, "show ip route", "", m6.format("It said nothing."))
    _refused(saved, R1, "show ip route", LEGEND, m6.format(
        "It said: 'Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP'."))
    _refused(saved, R1, "show ip route", "% Invalid input detected at '^' marker.\n",
             m6.format("It said: '% Invalid input detected at '^' marker'."))


def test_k9_no_ip_routing(saved: Path) -> None:
    for text in ("Default gateway is 192.0.2.1\n\nHost               Gateway           Last Use    Total Uses  Interface\n"
                 "ICMP redirect cache is empty\n",
                 "Default gateway is 192.0.2.1\n\nHost               Gateway           Last Use    Total Uses  Interface\n"
                 "203.0.113.9        192.0.2.2         0:01        12          Vlan1\n"
                 "203.0.113.10       192.0.2.2         0:02        3           Vlan1\n",
                 "Load for five secs: 1%/0%; one minute: 2%; five minutes: 2%\nDefault gateway is 192.0.2.1\n"
                 "ICMP redirect cache is empty\n"):
        _write(saved, "R1", "show ip route", text)
        assert len(routes(R1)) == 0 and device.record()[-1].ok


def test_k9_then_a_route(saved: Path) -> None:
    # Q1: K9 holds for the whole answer only; else its first line is unknown, and named
    line = "Default gateway is 192.0.2.1"
    text = line + "\n\nC        198.51.100.0/24 is directly connected, Vlan1\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", 1, line, ", and 1 more"))


# --- K6: a refusal at the start keeps its table (90.49 decision 4) --------------------------------

def test_refusal_first_then_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(saved, "R1", "show ip route", "                    ^\n% Invalid input detected at '^' marker.\n\n" + TABLE)
    assert len(routes(R1)) == 10
    assert not device.record()[0].ok and "warning: R1 refused 'show ip route'" in capsys.readouterr().err


# --- K7 / M9: log lines ----------------------------------------------------------------------------

LOG = "*Dec  8 09:00:01.123: %LINEPROTO-5-UPDOWN: Line protocol on Interface Tunnel0, changed state to up"


def test_m9_log_lines_on_four_platforms(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = HEAD + "O E2     198.51.100.64/26\n" + LOG + "\n           [110/20] via 192.0.2.2, 3d04h, Gi0/0/0\n"
    _write(saved, "R1", "show ip route", text)
    assert len(routes(R1)) == 1 and device.record()[-1].ok
    assert capsys.readouterr().err == (f"warning: R1 printed a log message inside its answer to 'show ip route', line "
                                       f"{_n(text, LOG)}; it is not part of the table: '{LOG}'\n" + _m33_u8(saved))
    for d, c, t, k in ((N1, "show ip route", NXOS, 2), (FW1, "show route", ASA, 2)):
        lines = t.splitlines()
        text = "\n".join(lines[:4] + [LOG] + lines[4:]) + "\n"
        _write(saved, d.name, c, text)
        assert len(routes(d)) == k
        assert f"warning: {d.name} printed a log message inside its answer to '{c}', line 5;" in capsys.readouterr().err


def test_m9_and_m1_on_a_cut_line(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = HEAD + "B        198.51.100.0/24 [20/0] via 192.0.2.1, 1w2d\n" + LOG + "\n1:02, GigabitEthernet0/0/1\n"
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", len(text.splitlines()),
                                                  "1:02, GigabitEthernet0/0/1"))
    assert "printed a log message" in capsys.readouterr().err


# --- nxos and asa: M10, C7, no C2 to C4 ------------------------------------------------------------

def test_m10_nxos_and_asa(saved: Path) -> None:
    for d, c, t in ((N1, "show ip route", NXOS), (FW1, "show route", ASA)):
        text = t + "something new\n"
        f = _write(saved, d.name, c, text)
        with pytest.raises(ValueError) as e:
            routes(d)
        assert str(e.value) == (f"The known layout for '{c}' on platform {d.platform} cannot read this answer, line "
                                f"{len(text.splitlines())}: 'something new'. .text and .lines hold the raw output."
                                f" Under --replay this answer is the saved file {f}.")
        assert device.record()[-1].ok  # W6
        with pytest.raises(ValueError, match=r"cannot read this answer\. \.text"):
            Output(text, c, d).table()  # Output.table() keeps its words


def test_m7_asa_name(saved: Path) -> None:
    line = "S        server-net 255.255.255.0 [1/0] via 198.51.100.1, outside"
    text = ASA + line + "\n"
    _refused(saved, FW1, "show route", text, _m("M7", "FW1", "show route", _n(text, line), line))


def test_m7_nxos_via_first(saved: Path) -> None:
    line = "    *via 192.0.2.1, [1/0], 3w2d, static"
    text = "IP Route Table for VRF \"default\"\n" + line + "\n"
    _refused(saved, N1, "show ip route", text, _m("M7", "N1", "show ip route", 2, line))


def test_nxos_route_not_found(saved: Path) -> None:
    _write(saved, "N1", "show ip route", "IP Route Table for VRF \"default\"\nRoute not found\n")
    assert len(routes(N1)) == 0


def test_nxos_asa_tails_read_as_today(saved: Path) -> None:
    text = NXOS.replace("intra\n", "intra, extra words\n")
    _write(saved, "N1", "show ip route", text)
    assert [str(r) for r in routes(N1)][-1] == "ospf-1 intra 198.51.100.0/24 via 192.0.2.1, Eth1/1"
    out = Output(text, "show ip route", N1)
    assert [repr(r) for r in device._route_rows(out)] == [repr(r) for r in out.table()]
    _write(saved, "FW1", "show route", ASA.replace("inside\n", "inside extra words\n"))
    assert routes(FW1).routes[-1].interface == "inside"


# --- C8 / M8: junos -------------------------------------------------------------------------------

def test_m8_junos(saved: Path) -> None:
    for extra, dest in (("<rt><rt-destination>198.51.100.0/24</rt-destination></rt>", "198.51.100.0/24"),
                        ("<rt><rt-destination>default</rt-destination><rt-entry><protocol-name>Static</protocol-name>"
                         "</rt-entry></rt>", "default"),
                        ("<rt><rt-destination>198.51.100.0/99</rt-destination><rt-entry><protocol-name>Static"
                         "</protocol-name></rt-entry></rt>", "198.51.100.0/99")):
        f = _write(saved, "SW1", JUNOS_CMD, JUNOS.format(extra=extra))
        with pytest.raises(ValueError) as e:
            routes(SW1)
        assert str(e.value) == (f"SW1 answered '{JUNOS_CMD}' with a route of the table inet.0 that Bogolang cannot "
                                f"read, destination '{dest}'. A table read without it could lack routes, so no table "
                                f"is given. Under --replay this answer is the saved file {f}.")
    _write(saved, "SW1", JUNOS_CMD, JUNOS.format(extra=""))
    assert len(routes(SW1)) == 1


# --- W: vrfs, snapshot, saved files ---------------------------------------------------------------

def test_vrf_table(saved: Path) -> None:
    line = "B  +     198.51.100.64/26 [20/0] via 192.0.2.1, 1w2d"
    text = " Routing Table: BLUE\n" + LEGEND + "\nGateway of last resort is not set\n\n" + line + "\n"
    f = _write(saved, "R1", "show ip route vrf BLUE", text)
    with pytest.raises(ValueError) as e:
        routes(R1, vrf="BLUE")
    assert type(e.value) is ValueError and str(e.value) == (
        _m("M1", "R1", "show ip route vrf BLUE", _n(text, line), line) + f" Under --replay this answer is the saved file {f}.")
    _write(saved, "R1", "show ip route vrf BLUE", text.replace(line, "S        203.0.113.0/24 [1/0] via 192.0.2.5"))
    assert len(routes(R1, vrf="BLUE")) == 1  # K3: a space in front


def test_vrf_error_first(saved: Path) -> None:
    _write(saved, "R1", "show ip route vrf BLUE", "Routing Table: RED\nsomething new\n")
    with pytest.raises(VrfError):
        routes(R1, vrf="BLUE")


def _snap_files(saved: Path, name: str, routes_text: str) -> None:
    for cmd, text in (("show cdp neighbors detail", ""),
                      ("show ip interface brief",
                       "Interface              IP-Address      OK? Method Status                Protocol\n"),
                      ("show running-config", f"hostname {name}\n"), ("show ip route", routes_text)):
        _write(saved, name, cmd, text)


def test_snapshot_all_or_nothing(saved: Path) -> None:
    bad = HEAD + "O E2     198.51.100.64/26\n"
    _snap_files(saved, "R1", bad)
    with pytest.raises(ValueError) as e:
        snapshot(R1)
    f = saved / "R1" / "show_ip_route.txt"
    assert str(e.value) == (_m("M3", "R1", "show ip route", len(bad.splitlines()), "O E2     198.51.100.64/26")
                            + f" Under --replay this answer is the saved file {f}. snapshot() returned nothing.")
    _write(saved, "R1", "show ip route", TABLE)
    vrf = _write(saved, "R1", "show ip route vrf BLUE", "Routing Table: BLUE\n" + bad)
    with pytest.raises(ValueError) as e:
        snapshot(R1, vrfs=["BLUE"])
    assert type(e.value) is ValueError and str(e.value).endswith(
        f"Under --replay this answer is the saved file {vrf}. snapshot() returned nothing.")
    _write(saved, "R1", "show ip route vrf BLUE", "Routing Table: BLUE\n" + TABLE)
    s = snapshot(R1, vrfs=["BLUE"])
    assert len(s.routes) == 10 and len(s.vrf_routes["BLUE"]) == 10


def test_snapshot_asa_c7(saved: Path) -> None:
    for cmd, text in (("show interface ip brief", ""), ("show running-config", "hostname FW1\n"),
                      ("show route", ASA + "S        server-net 255.255.255.0 [1/0] via 198.51.100.1, outside\n")):
        _write(saved, "FW1", cmd, text)
    with pytest.raises(ValueError, match=r"cannot read as a subnet, line 10: .* snapshot\(\) returned nothing\.$"):
        snapshot(FW1)


def test_old_snapshot_file_unchanged(saved: Path, tmp_path: Path) -> None:
    f = tmp_path / "old.json"
    f.write_text(json.dumps({
        "format": "bogolang snapshot", "version": 1, "device": "FW1", "ip": "192.0.2.104", "platform": "asa",
        "taken": "2026-11-01T09:00:00+01:00",
        "routes": [{"protocol": "S", "type": "", "network": "server-net", "netmask": "255.255.255.0"},
                   {"protocol": "C", "type": "", "network": "192.0.2.0", "netmask": "255.255.255.0",
                    "nexthopif": "inside"}, {"network": "", "prefix_length": ""}],
        "neighbors": [], "interfaces": [], "config": "hostname FW1\n", "config_taken": "2026-11-01T08:00:00+00:00"}),
        encoding="utf-8")
    from bogolang.snapshot import load_snapshot
    assert [str(r) for r in routes(load_snapshot(str(f)))] == ["C 192.0.2.0/24 is directly connected, inside"]


# --- P2, P3, P5, M11, M12 --------------------------------------------------------------------------

def test_m11_reader_saw_no_line(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import textfsm
    f = _write(saved, "R1", "show ip route", TABLE)
    monkeypatch.setattr(textfsm.TextFSM, "ParseText", lambda self, text, eof=True: [])
    with pytest.raises(RuntimeError) as e:
        routes(R1)
    assert str(e.value) == (
        f"R1: the reader of tables did not see every line of the answer to 'show ip route' (0 of "
        f"{len(TABLE.splitlines())} lines), so no table is given. The textfsm in use, version {textfsm.__version__}, "
        "does not work as this version of Bogolang expects; Bogolang carries textfsm 2.1.1. A project that installs "
        "its own textfsm or ntc-templates can cause this: remove it from bogo.toml and run bogo sync."
        f" Under --replay this answer is the saved file {f}.")


def test_pinned_textfsm_version() -> None:
    pins = (ROOT / "tools" / "versions.txt").read_text(encoding="utf-8")
    assert f"textfsm=={device._TEXTFSM_PINNED}" in pins.splitlines()


def _templates(tmp_path: Path) -> Path:
    import ntc_templates
    folder = tmp_path / "templates"
    shutil.copytree(Path(ntc_templates.__file__).parent / "templates", folder)
    return folder


def test_templates_dir_and_rules_by_kind(saved: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _templates(tmp_path / "t")
    layout = folder / "cisco_ios_show_ip_route.textfsm"
    layout.write_text("# one comment\n# two comments\n" + layout.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("NTC_TEMPLATES_DIR", str(folder))
    _write(saved, "R1", "show ip route", TABLE)
    assert len(routes(R1)) == 10
    line = "O E2     198.51.100.64/26"
    text = HEAD + line + "\n"
    _refused(saved, R1, "show ip route", text, _m("M3", "R1", "show ip route", _n(text, line), line))
    # the folder named is the one read: a layout that reads nothing gives M6 (no Gateway line seen by the layout)
    layout.write_text(layout.read_text(encoding="utf-8").replace("^Gateway.* -> Routes", "^NoSuchLine -> Routes"),
                      encoding="utf-8")
    with pytest.raises(ValueError, match="cannot read"):
        routes(R1)


def test_m12_two_layouts(saved: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _templates(tmp_path / "t")
    index = folder / "index"
    text = index.read_text(encoding="utf-8")
    old = "cisco_ios_show_ip_route.textfsm, .*, cisco_ios,"
    assert old in text
    index.write_text(text.replace(old, "cisco_ios_show_ip_route.textfsm:cisco_ios_show_ip_route.textfsm, .*, cisco_ios,"),
                     encoding="utf-8")
    monkeypatch.setenv("NTC_TEMPLATES_DIR", str(folder))
    f = _write(saved, "R1", "show ip route", TABLE)
    with pytest.raises(RuntimeError) as e:
        routes(R1)
    assert str(e.value) == (f"R1: the layouts folder {folder} names 2 layouts for 'show ip route' on platform iosxe. "
                            "Bogolang reads a routing table with one layout only, so no table is given."
                            f" Under --replay this answer is the saved file {f}.")


def test_no_layout(saved: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _templates(tmp_path / "t")
    index = folder / "index"
    index.write_text("\n".join(x for x in index.read_text(encoding="utf-8").splitlines()
                               if not x.startswith("cisco_ios_show_ip_route.textfsm")) + "\n", encoding="utf-8")
    monkeypatch.setenv("NTC_TEMPLATES_DIR", str(folder))
    _write(saved, "R1", "show ip route", TABLE)
    with pytest.raises(ValueError, match=r"^There is no known layout for 'show ip route' on platform iosxe\."):
        routes(R1)


def test_output_table_unchanged() -> None:
    text = HEAD + "B  +     198.51.100.64/26 [20/0] via 192.0.2.1, 1w2d\nO E2     198.51.100.64/26\n"
    assert [r.network for r in Output(text, "show ip route", R1).table()] == []


# --- X52: every saved route answer of the repository that is not refused, same rows as Output.table() --
# (Q13 point 7: the rows of interface-only lines apart; no saved answer of the repository holds one, and X62
# proves the two differ only there)

def _saved_answers() -> list[tuple[Path, str, str]]:
    found = []
    for top in ("tests", "examples", "conformance", "docs"):
        for f in sorted((ROOT / top).rglob("*.txt")):
            name = f.name
            if "display_xml" in name or "active_path" in name:
                continue
            if name.startswith("show_ip_route"):
                text = f.read_text(encoding="utf-8")
                nxos = "ubest/mbest" in text or "IP Route Table for VRF" in text
                found.append((f, "nxos" if nxos else "iosxe", "show ip route" + (" vrf x" if "vrf" in name else "")))
            elif name == "show_route.txt":
                found.append((f, "asa", "show route"))
    return found


def test_saved_answers_same_rows_as_output_table() -> None:
    found = _saved_answers()
    assert len(found) >= 20
    same = 0
    for f, platform, command in found:
        out = Output(f.read_text(encoding="utf-8"), command, Device(name="X", ip=IP("192.0.2.1"), platform=platform))
        try:
            rows = device._route_rows(out)
        except ValueError:
            continue
        assert [repr(r) for r in rows] == [repr(r) for r in out.table()], f
        same += 1
    assert same >= 15


def test_m9_text_cut(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = LOG + " " + "z" * 130
    _write(saved, "R1", "show ip route", HEAD + log + "\n" + BODY)
    assert len(routes(R1)) == 10
    assert capsys.readouterr().err.endswith(f"'{log[:120]}...'\n" + _m33_u8(saved))


# --- Q13: the interface-only line (X62 to X69), and C5 under an `is variably subnetted` header -----

IONLY = "S        198.51.100.158 [0/0], TLS-VIF0"
Q13_HEAD = HEAD + "S*    0.0.0.0/0 [1/0] via 192.0.2.1\n"
Q13_END = "C        203.0.113.0/24 is directly connected, GigabitEthernet0/0/1\n"


def _q13(line: str = IONLY, after: str = "", header: str = "      198.51.100.0/32 is subnetted, 2 subnets") -> str:
    return (Q13_HEAD + header + "\nS        198.51.100.157 [1/0] via 192.0.2.1\n" + line + "\n" + after + Q13_END)


def test_x62_interface_only_line_read(saved: Path) -> None:
    text = _q13()
    _write(saved, "R1", "show ip route", text)
    t = routes(R1)
    assert [str(r) for r in t] == ["S 0.0.0.0/0 via 192.0.2.1", "S 198.51.100.157/32 via 192.0.2.1",
                                   "S 198.51.100.158/32 is directly connected, TLS-VIF0",
                                   "C 203.0.113.0/24 is directly connected, GigabitEthernet0/0/1"]
    out = Output(text, "show ip route", R1)
    rows = device._route_rows(out)
    want = {"vrf": "", "protocol": "S", "type": "", "flag": "", "network": "198.51.100.158", "prefix_length": "32",
            "distance": "0", "metric": "0", "nexthop_ip": "", "nexthop_vrf": "", "uptime": "", "nexthop_if": "TLS-VIF0"}
    assert {k: getattr(rows[2], k) for k in want} == want
    old = out.table()  # X68 with X62: the two differ only by the row of the line
    assert [repr(r) for r in rows[:2] + rows[3:]] == [repr(r) for r in old]
    assert device.record()[0].ok


def test_x63_any_code(saved: Path) -> None:
    _write(saved, "R1", "show ip route", _q13(IONLY.replace("S", "B", 1)))
    assert str(routes(R1).routes[2]) == "B 198.51.100.158/32 is directly connected, TLS-VIF0"


def test_x64_under_variably_subnetted_m5(saved: Path) -> None:
    text = Q13_HEAD + "      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks\n" + IONLY + "\n" + Q13_END
    _refused(saved, R1, "show ip route", text, _m("M5", "R1", "show ip route", _n(text, IONLY), IONLY))


def test_c5_layout_maskless_under_variably_m5(saved: Path) -> None:
    line = "S        198.51.100.64 [1/0] via 192.0.2.5"
    text = Q13_HEAD + "      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks\n" + line + "\n" + Q13_END
    _refused(saved, R1, "show ip route", text, _m("M5", "R1", "show ip route", _n(text, line), line))
    # a variably header, then an `is subnetted` header: the last one gives the mask
    text = Q13_HEAD + "      198.51.100.0/24 is variably subnetted, 2 subnets, 2 masks\n" \
        + "      203.0.113.0/26 is subnetted, 1 subnets\n" + line.replace("198.51.100.64", "203.0.113.64") + "\n"
    _write(saved, "R1", "show ip route", text)
    assert str(routes(R1).routes[-1]) == "S 203.0.113.64/26 via 192.0.2.5"


def test_x65_via_after_the_line_m4(saved: Path) -> None:
    via = "                [1/0] via 192.0.2.9"
    text = _q13(after=via + "\n")
    _refused(saved, R1, "show ip route", text, _m("M4", "R1", "show ip route", _n(text, via), via))


def test_x66_with_a_mask_m2(saved: Path) -> None:
    line = "S        198.51.100.158/32 [0/0], TLS-VIF0"
    text = _q13(line)
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", _n(text, line), line,
                                                  rest="[0/0], TLS-VIF0"))


def test_x67_text_after_the_name_m2(saved: Path) -> None:
    line = IONLY + " extra"
    text = _q13(line)
    _refused(saved, R1, "show ip route", text, _m("M2", "R1", "show ip route", _n(text, line), line,
                                                  rest="[0/0], TLS-VIF0 extra"))


def test_x68_output_table_three_rows() -> None:
    assert [r.network for r in Output(_q13(), "show ip route", R1).table()] == ["0.0.0.0", "198.51.100.157",
                                                                               "203.0.113.0"]


def test_x69_snapshot(saved: Path) -> None:
    _snap_files(saved, "R1", _q13())
    s = snapshot(R1)
    assert [r.nexthop_if for r in s.routes if r.network == "198.51.100.158"] == ["TLS-VIF0"]
    assert "S 198.51.100.158/32 is directly connected, TLS-VIF0" in [str(r) for r in routes(s)]


def test_interface_only_not_a_subnet_m7(saved: Path) -> None:
    # the second review: C7 holds on the row of an interface-only line too
    line = IONLY.replace("198.51.100.158", "198.51.100.300")
    text = _q13(line)
    _refused(saved, R1, "show ip route", text, _m("M7", "R1", "show ip route", _n(text, line), line))


def test_interface_only_before_gateway_m1(saved: Path) -> None:
    # the second review: before the first Gateway line the line is unknown, whatever its form
    text = LEGEND + IONLY + "\n\nGateway of last resort is 192.0.2.1 to network 0.0.0.0\n\n" + Q13_END
    _refused(saved, R1, "show ip route", text, _m("M1", "R1", "show ip route", _n(text, IONLY), IONLY))


def test_interface_only_spaces_at_end_and_vrf(saved: Path) -> None:
    _write(saved, "R1", "show ip route vrf BLUE", "Routing Table: BLUE\n" + _q13(IONLY + "   "))
    t = device._route_rows(Output("Routing Table: BLUE\n" + _q13(IONLY + "   "), "show ip route vrf BLUE", R1))
    assert t[2].vrf == "BLUE" and t[2].nexthop_if == "TLS-VIF0"
    assert len(routes(R1, vrf="BLUE")) == 4


# --- Q14: X70 to X76 --------------------------------------------------------------------------------

L4 = "Codes: C - connected\n\nGateway of last resort is not set\n\n"


def test_x70_default_gateway_alone_m1(saved: Path) -> None:
    line = "Default gateway is 192.0.2.1"
    _refused(saved, R1, "show ip route", line + "\n", _m("M1", "R1", "show ip route", 1, line))


def test_default_gateway_not_set_alone_m1(saved: Path) -> None:
    # the second review: K9 needs the cache line or a row after its first line (Q1, Q14 a)
    line = "Default gateway is not set"
    _refused(saved, R1, "show ip route", line + "\n", _m("M1", "R1", "show ip route", 1, line))


def test_x71_default_gateway_not_set(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(saved, "R1", "show ip route", "Default gateway is not set\n\nHost               Gateway           Last Use"
           "    Total Uses  Interface\nICMP redirect cache is empty\n")
    assert len(routes(R1)) == 0 and device.record()[-1].ok and capsys.readouterr().err == _m33_u8(saved)


def test_x72_junos_snapshot_m8_both_suffixes(saved: Path) -> None:
    f = _write(saved, "SW1", JUNOS_CMD, JUNOS.replace("192.0.2.0/24", "203.0.113.0/24").format(
        extra="<rt><rt-destination>198.51.100.0/24</rt-destination></rt>"))
    with pytest.raises(ValueError) as e:
        snapshot(SW1)
    assert str(e.value) == (f"SW1 answered '{JUNOS_CMD}' with a route of the table inet.0 that Bogolang cannot read, "
                            "destination '198.51.100.0/24'. A table read without it could lack routes, so no table is "
                            f"given. Under --replay this answer is the saved file {f}. snapshot() returned nothing.")


def test_x73_two_log_lines(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    l6 = "*Dec  8 10:00:00.123: %LINK-3-UPDOWN: Interface Gi0/1, changed state to up"
    l8 = "*Dec  8 10:00:01.456: %LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/1, changed state to up"
    _write(saved, "R1", "show ip route", L4 + "C        198.51.100.0/24 is directly connected, Gi0/0\n" + l6
           + "\nC        203.0.113.0/24 is directly connected, Gi0/1\n" + l8 + "\n")
    assert [str(r) for r in routes(R1)] == ["C 198.51.100.0/24 is directly connected, Gi0/0",
                                            "C 203.0.113.0/24 is directly connected, Gi0/1"]
    w = "warning: R1 printed a log message inside its answer to 'show ip route', line {}; it is not part of the table: '{}'\n"
    assert capsys.readouterr().err == w.format(6, l6) + w.format(8, l8) + _m33_u8(saved)
    assert device.record()[-1].ok


def test_x74_snapshot_c7(saved: Path) -> None:
    line = "C        198.51.100.300/24 is directly connected, GigabitEthernet0/0/1"
    _snap_files(saved, "R1", L4 + line + "\nC        203.0.113.0/24 is directly connected, Gi0/1\n")
    f = saved / "R1" / "show_ip_route.txt"
    with pytest.raises(ValueError) as e:
        snapshot(R1)
    assert str(e.value) == (_m("M7", "R1", "show ip route", 5, line) + f" Under --replay this answer is the saved file "
                            f"{f}. snapshot() returned nothing.")


def test_x75_guard_before_reading(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import textfsm
    f = _write(saved, "R1", "show ip route", L4 + "C        198.51.100.0/24 is directly connected, Gi0/0\n")
    reset = textfsm.TextFSM.Reset

    def renamed(self: object) -> None:  # the stub: the row list under another name
        reset(self)
        self.__dict__["_rows"] = self.__dict__.pop("_result")

    monkeypatch.setattr(textfsm.TextFSM, "Reset", renamed)
    monkeypatch.setattr(textfsm, "__version__", "9.9.9-stub")
    with pytest.raises(RuntimeError) as e:
        routes(R1)
    assert str(e.value) == (
        "R1: the reader of tables did not see every line of the answer to 'show ip route' (0 of 5 lines), so no table "
        "is given. The textfsm in use, version 9.9.9-stub, does not work as this version of Bogolang expects; Bogolang "
        "carries textfsm 2.1.1. A project that installs its own textfsm or ntc-templates can cause this: remove it "
        f"from bogo.toml and run bogo sync. Under --replay this answer is the saved file {f}.")


@pytest.mark.parametrize("part", ["_CheckLine", "_CheckRule"])
def test_guard_methods(saved: Path, monkeypatch: pytest.MonkeyPatch, part: str) -> None:
    import textfsm
    _write(saved, "R1", "show ip route", TABLE)
    monkeypatch.delattr(textfsm.TextFSM, part)
    with pytest.raises(RuntimeError, match=r"\(0 of \d+ lines\)"):
        routes(R1)


@pytest.mark.parametrize("part", ["record_op", "new_state", "line_op"])
def test_guard_rule_parts(saved: Path, monkeypatch: pytest.MonkeyPatch, part: str) -> None:
    import textfsm
    _write(saved, "R1", "show ip route", TABLE)
    init = textfsm.TextFSMRule.__init__

    def drop(self: object, *a: object, **k: object) -> None:
        init(self, *a, **k)
        self.__dict__.pop(part, None)

    monkeypatch.setattr(textfsm.TextFSMRule, "__init__", drop)
    monkeypatch.setattr(textfsm.TextFSM, "_ValidateFSM", lambda self: True)  # the stub's own check uses the old name
    with pytest.raises(RuntimeError, match=r"\(0 of \d+ lines\)"):
        routes(R1)


def test_guard_value_parts(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import textfsm
    _write(saved, "R1", "show ip route", TABLE)
    parse = textfsm.TextFSMValue.Parse

    def drop(self: object, value: str) -> None:
        parse(self, value)
        self.__dict__.pop("regex", None)

    monkeypatch.setattr(textfsm.TextFSMValue, "Parse", drop)
    with pytest.raises(RuntimeError, match=r"\(0 of \d+ lines\)"):
        routes(R1)


def test_seen_counts_rules_tried(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import textfsm
    _write(saved, "R1", "show ip route", TABLE)

    def no_rules(self: object, line: str) -> None:  # a textfsm that calls the line hook but tries no rule through it
        pass

    monkeypatch.setattr(textfsm.TextFSM, "_CheckLine", no_rules)
    with pytest.raises(RuntimeError, match=rf"\(0 of {len(TABLE.splitlines())} lines\)"):
        routes(R1)


def test_x76_refusal_only_m6(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = "                ^\n% Invalid input detected at '^' marker.\n"
    f = _write(saved, "R1", "show ip route", text)
    with pytest.raises(ValueError) as e:
        routes(R1)
    assert str(e.value) == (
        "R1 did not answer 'show ip route' with a whole routing table: it holds no line 'Gateway of last resort', and "
        "it is not the answer of a device with no IP routing. It said: '% Invalid input detected at '^' marker'. A "
        "table read from it could lack routes, so no table is given. Read it again. Under --replay this answer is the "
        f"saved file {f}.")
    assert capsys.readouterr().err == "warning: R1 refused 'show ip route': % Invalid input detected at '^' marker.\n"
    rec = device.record()[-1]
    assert not rec.ok and rec.error == "% Invalid input detected at '^' marker."
