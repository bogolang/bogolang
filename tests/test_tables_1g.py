"""Step 1g of 0.4.0 (DESIGN.md 91.2 section 6, 91.8): routes() on nxos, asa and junos give the IPv4 table with
families (4,) and the reason U9, nothing IPv6 is sent, and on nxos and asa (91.8 G8) a network line with nothing
under it is M3 (90.61 C3, rulings G5 to G8). The builder's own tests, on saved answers (replay). Nothing here opens a connection. Answers use the
ranges kept for documents."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import routes
from bogolang.snapshot import snapshot

N1 = Device(name="N1", ip=IP("192.0.2.103"), platform="nxos")
FW1 = Device(name="FW1", ip=IP("192.0.2.104"), platform="asa")
SW1 = Device(name="SW1", ip=IP("192.0.2.105"), platform="junos")
NX_CMD, ASA_CMD, JUNOS_CMD = "show ip route", "show route", "show route active-path | display xml"
TAIL = (" A table read without it could lack routes, so no table is given. This version of Bogolang does not read "
        "this form of line. The whole answer is the .text of s.show(\"{}\") on a session from ssh(d).")

NX_HEAD = """\
IP Route Table for VRF "{vrf}"
'*' denotes best ucast next-hop
'**' denotes best mcast next-hop
'[x/y]' denotes [preference/metric]
'%<string>' in via output denotes VRF <string>

"""
NX_BODY = """\
0.0.0.0/0, ubest/mbest: 1/0
    *via 192.0.2.1, [1/0], 3w2d, static
198.51.100.0/24, ubest/mbest: 1/0
    *via 192.0.2.1, Eth1/1, [110/41], 1w2d, ospf-1, intra
"""
NXOS = NX_HEAD.format(vrf="default") + NX_BODY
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
</route-table>
</route-information>
</rpc-reply>
"""
# an IPv6 answer that would read whole on ios: it must never be asked for on these platforms (1g-2)
V6 = "IPv6 Routing Table - default - 1 entries\nL   FF00::/8 [0/0]\n     via Null0, receive\n"


def u9(p: str) -> str:
    return f"on platform {p} this version of Bogolang reads the IPv4 table only"


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.delenv("NTC_TEMPLATES_DIR", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def _write(folder: Path, name: str, command: str, text: str) -> Path:
    d = folder / name
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{device._slug(command)}.txt"
    f.write_bytes(text.encode("utf-8"))
    return f


def _m(kind: str, d: str, c: str, n: int, line: str, more: str = "") -> str:
    head = {"M3": "a network line that no route line follows",
            "M7": "a route whose network Bogolang cannot read as a subnet"}[kind]
    return f"{d} answered '{c}' with {head}, line {n}: '{line}'{more}." + TAIL.format(c)


# --- 1g-1, 1g-2: the IPv4 table, families (4,), U9, nothing IPv6 sent, no M33 ---------------------------

# Changed on 2026-12-14 by DESIGN.md 91.10 1c-6: U9 is no longer given on junos, so X77 left this list. Its answer
# holds no inet6.0: since 1c-2 that is U12 with one M33 line (test_x77_junos_now_u12 below).
@pytest.mark.parametrize("d, c, text, n", [(N1, NX_CMD, NXOS, 2), (FW1, ASA_CMD, ASA, 2)], ids=["X75-nxos", "X76-asa"])
def test_x75_x77_ipv4_table_u9(saved: Path, capsys: pytest.CaptureFixture[str], d: Device, c: str, text: str,
                               n: int) -> None:
    _write(saved, d.name, c, text)
    _write(saved, d.name, "show ipv6 route", V6)  # there, and never read
    t = routes(d)
    assert len(t) == n and all(r.net.version == 4 for r in t)
    assert t.families == (4,) and t.ipv6_unread == u9(d.platform)
    assert [(r.device, r.command, r.ok) for r in device.record()] == [(d.name, c, True)]  # one row, nothing IPv6
    assert capsys.readouterr().err == ""  # no M33 for U9 (G7)
    for call in ("lookup", "lookup_all"):
        with pytest.raises(ValueError) as e:
            getattr(t, call)(IP("2001:db8::1"))
        assert str(e.value) == (f"The routing table of {d.name} was not read for IPv6: {u9(d.platform)}. "
                                f"{call}(2001:db8::1) cannot say whether a route exists.")
    with pytest.raises(ValueError) as e:
        t.ipv6
    assert str(e.value) == (f"The routing table of {d.name} was not read for IPv6: {u9(d.platform)}. "
                            "Its IPv6 routes cannot be given.")
    assert t.ipv4.families == (4,) and len(t.ipv4) == n and t.ipv4.ipv6_unread == ""
    assert t.lookup(IP("192.0.2.9")) is not None


def test_x77_junos_now_u12(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = _write(saved, "SW1", JUNOS_CMD, JUNOS)
    t = routes(SW1)
    assert len(t) == 1 and t.families == (4,)
    assert t.ipv6_unread == f"the answer to '{JUNOS_CMD}' holds no table inet6.0; under --replay this answer is the saved file {f}"
    assert [(r.device, r.command, r.ok) for r in device.record()] == [("SW1", JUNOS_CMD, True)]
    assert capsys.readouterr().err.count("warning: SW1: the IPv6 routing table was not read: ") == 1


def test_ipv4_rows_as_today(saved: Path) -> None:
    _write(saved, "N1", NX_CMD, NXOS)
    _write(saved, "FW1", ASA_CMD, ASA)
    assert [str(r) for r in routes(N1)] == ["static 0.0.0.0/0 via 192.0.2.1",
                                            "ospf-1 intra 198.51.100.0/24 via 192.0.2.1, Eth1/1"]
    assert [str(r) for r in routes(FW1)] == ["S 0.0.0.0/0 via 198.51.100.1, outside",
                                             "C 192.0.2.0/24 is directly connected, inside"]


def test_vrf_nxos_u9(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(saved, "N1", "show ip route vrf BLUE", NX_HEAD.format(vrf="BLUE") + NX_BODY)
    _write(saved, "N1", "show ipv6 route vrf BLUE", V6)
    t = routes(N1, vrf="BLUE")
    assert len(t) == 2 and t.families == (4,) and t.ipv6_unread == u9("nxos")
    assert [r.command for r in device.record()] == ["show ip route vrf BLUE"]
    assert capsys.readouterr().err == ""


def test_snapshot_tables_keep_u10(saved: Path) -> None:
    """1g-4: snapshot(d) as today; routes(s) keeps U10 (1b-5), not U9."""
    _write(saved, "FW1", ASA_CMD, ASA)
    _write(saved, "FW1", "show interface ip brief",
           "Interface                  IP-Address      OK? Method Status                Protocol\n")
    _write(saved, "FW1", "show running-config", "hostname FW1\n")
    t = routes(snapshot(FW1))
    # changed 2026-12-14 (DESIGN.md 91.10 1f-10, X169): U10 is no longer given; a snapshot of asa has families None,
    # so routes(s) gives U9, the reason of its platform
    assert t.families == (4,) and t.ipv6_unread == "on platform asa this version of Bogolang reads the IPv4 table only"


def test_aireos_has_no_routes(saved: Path) -> None:
    with pytest.raises(Exception) as e:
        routes(Device(name="W1", ip=IP("192.0.2.106"), platform="aireos"))
    assert "routes()" in str(e.value)
    assert device.record() == []


def test_hand_table_unchanged() -> None:
    """A table built by hand keeps None (1b-4); only the tables read from these platforms change."""
    from bogolang.routes import RouteTable
    assert RouteTable([]).families is None and RouteTable([]).lookup(IP("2001:db8::1")) is None


# --- 1g-3: C3 on nxos ---------------------------------------------------------------------------------

def test_x78_network_line_then_another(saved: Path) -> None:
    line = "198.51.100.0/24, ubest/mbest: 1/0"
    text = NX_HEAD.format(vrf="default") + line + "\n" + NX_BODY
    f = _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert type(e.value) is ValueError
    assert str(e.value) == _m("M3", "N1", NX_CMD, 7, line) + f" Under --replay this answer is the saved file {f}."
    assert [(r.command, r.ok) for r in device.record()] == [(NX_CMD, True)]  # W6: the record row is ok


def test_x79_network_line_at_the_end(saved: Path) -> None:
    line = "203.0.113.0/24, ubest/mbest: 1/0"
    text = NXOS + line + "\n\n"
    f = _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value) == _m("M3", "N1", NX_CMD, 11, line) + f" Under --replay this answer is the saved file {f}."


def test_more_counts_the_other_lines(saved: Path) -> None:
    a, b = "203.0.113.0/26, ubest/mbest: 1/0", "203.0.113.64/26, ubest/mbest: 1/0"
    text = NX_HEAD.format(vrf="default") + a + "\n" + NX_BODY + b + "\n"
    f = _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value) == (_m("M3", "N1", NX_CMD, 7, a, ", and 1 more")
                            + f" Under --replay this answer is the saved file {f}.")


def test_m7_and_m3_first_line_speaks(saved: Path) -> None:
    """A via line first (C7, as 0.3.0) and a network line alone later: the first line speaks, MORE counts both."""
    via, net = "    *via 192.0.2.1, [1/0], 3w2d, static", "203.0.113.0/24, ubest/mbest: 1/0"
    text = 'IP Route Table for VRF "default"\n' + via + "\n" + net + "\n"
    _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value).startswith(_m("M7", "N1", NX_CMD, 2, via, ", and 1 more").split(" A table")[0])


def test_blank_and_log_lines_between_read(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = "2026 Dec 13 09:00:01 N1 %ETHPORT-5-IF_UP: Interface Ethernet1/2 is up"
    text = NX_HEAD.format(vrf="default") + "0.0.0.0/0, ubest/mbest: 1/0\n\n" + log + "\n" + NX_BODY.split("\n", 1)[1]
    _write(saved, "N1", NX_CMD, text)
    t = routes(N1)
    assert len(t) == 2
    assert "printed a log message" in capsys.readouterr().err  # M9 as today


@pytest.mark.parametrize("after", ["Route not found", 'IP Route Table for VRF "other"'], ids=["not-found", "vrf-line"])
def test_network_line_then_a_line_that_is_not_a_via(saved: Path, after: str) -> None:
    line = "198.51.100.0/24, ubest/mbest: 1/0"
    text = NX_HEAD.format(vrf="default") + line + "\n" + after + "\n"
    _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value).startswith(f"N1 answered '{NX_CMD}' with a network line that no route line follows, line 7: ")


def _m10(c: str, platform: str, n: int, line: str, f: Path) -> str:
    return (f"The known layout for '{c}' on platform {platform} cannot read this answer, line {n}: '{line}'. .text "
            f"and .lines hold the raw output. Under --replay this answer is the saved file {f}.")


def test_g6_network_line_before_a_line_the_layout_refuses(saved: Path) -> None:
    """91.8 G6: the line right after the network line is one the layout refuses: M10 names that line (as 0.3.0),
    not M3 on the network line. Blank lines between change nothing."""
    line = "198.51.100.0/24, ubest/mbest: 1/0"
    for gap in ("", "\n"):
        text = NX_HEAD.format(vrf="default") + line + "\n" + gap + "something new\n"
        f = _write(saved, "N1", NX_CMD, text)
        with pytest.raises(ValueError) as e:
            routes(N1)
        assert str(e.value) == _m10(NX_CMD, "nxos", 8 + len(gap), "something new", f)


def test_g6_a_wrapped_via_line_as_0_3_0(saved: Path) -> None:
    """91.8 G6, the pinned example: a via line wrapped onto a second line gives what 0.3.0 gave, M10 on the first
    half, the line the layout refuses."""
    wrapped = "    *via 192.0.2.2, Eth1/1, [110/41], 2d01h,"
    text = NXOS + "203.0.113.0/24, ubest/mbest: 1/0\n" + wrapped + "\n    ospf-1, intra\n"
    f = _write(saved, "N1", NX_CMD, text)
    for call in (lambda: routes(N1), lambda: snapshot(N1)):
        with pytest.raises(ValueError) as e:
            call()
        assert str(e.value).startswith(_m10(NX_CMD, "nxos", 12, wrapped, f))


def test_g6_an_earlier_network_line_alone_still_speaks(saved: Path) -> None:
    """G1 and G6: C3 still looks at the lines before the one where the layout stopped (not only when it did not
    stop); an earlier network line with nothing under it is the first failing line."""
    a = "203.0.113.0/24, ubest/mbest: 1/0"
    text = NX_HEAD.format(vrf="default") + a + "\n" + NX_BODY + "something new\n"
    f = _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value) == _m("M3", "N1", NX_CMD, 7, a) + f" Under --replay this answer is the saved file {f}."


def test_g7_a_via_line_that_makes_no_route_after_a_network_line(saved: Path) -> None:
    """91.8 G7 (P1): the via line right after a network line adds a row that makes no route (C7): M3 on the
    network line, and the via line counts in MORE (G2)."""
    net, via = "203.0.113.0/24, ubest/mbest: 1/0", "    *via 192.0.2.300, Eth1/1, [110/41], 1w2d, ospf-1, intra"
    text = NXOS + net + "\n" + via + "\n"
    f = _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value) == (_m("M3", "N1", NX_CMD, 11, net, ", and 1 more")
                            + f" Under --replay this answer is the saved file {f}.")


def test_g1_line_the_layout_refuses_first(saved: Path) -> None:
    text = NXOS + "something new\n203.0.113.0/24, ubest/mbest: 1/0\n"
    f = _write(saved, "N1", NX_CMD, text)
    with pytest.raises(ValueError) as e:
        routes(N1)
    assert str(e.value) == (f"The known layout for '{NX_CMD}' on platform nxos cannot read this answer, line 11: "
                            "'something new'. .text and .lines hold the raw output. "
                            f"Under --replay this answer is the saved file {f}.")


def test_g1_snapshot_fails_too(saved: Path) -> None:
    line = "203.0.113.0/24, ubest/mbest: 1/0"
    f = _write(saved, "N1", NX_CMD, NXOS + line + "\n")
    with pytest.raises(ValueError) as e:
        snapshot(N1)
    assert str(e.value) == (_m("M3", "N1", NX_CMD, 11, line) + f" Under --replay this answer is the saved file {f}."
                            " snapshot() returned nothing.")
    assert [(r.command, r.ok) for r in device.record()] == [(NX_CMD, True)]  # no later command was sent (T6.20)


def test_vrf_m3(saved: Path) -> None:
    line = "203.0.113.0/24, ubest/mbest: 1/0"
    _write(saved, "N1", "show ip route vrf BLUE", NX_HEAD.format(vrf="BLUE") + NX_BODY + line + "\n")
    with pytest.raises(ValueError, match="a network line that no route line follows, line 11: "):
        routes(N1, vrf="BLUE")


def test_x80_route_not_found(saved: Path) -> None:
    _write(saved, "N1", NX_CMD, 'IP Route Table for VRF "default"\nRoute not found\n')
    t = routes(N1)
    assert len(t) == 0 and t.families == (4,)


def test_x81_tail_read_no_c2_no_c4(saved: Path) -> None:
    """PF47: C2 and C4 stay off on nxos. A via line with a tail is read (90.61 X60); a via line with no network
    is C7 (M7), as 0.3.0, never M4."""
    _write(saved, "N1", NX_CMD, NXOS.replace("intra\n", "intra, extra words\n"))
    assert [str(r) for r in routes(N1)][-1] == "ospf-1 intra 198.51.100.0/24 via 192.0.2.1, Eth1/1"
    via = "    *via 192.0.2.1, [1/0], 3w2d, static"
    _write(saved, "N1", NX_CMD, 'IP Route Table for VRF "default"\n' + via + "\n")
    with pytest.raises(ValueError, match="cannot read as a subnet, line 2"):
        routes(N1)


ASA_NET = "S        198.51.100.0 255.255.255.0"  # the multiline route line of the asa layout: a network line
ASA_VIA = "           [1/0] via 192.0.2.2, outside"


def test_asa_c3_g8(saved: Path) -> None:
    """91.8 G8: the asa layout has a network line of its own (its multiline rule). Read whole when its via line
    follows; M3 when another route, a blank line or the end follows (0.3.0 dropped the route in silence)."""
    _write(saved, "FW1", ASA_CMD, ASA + ASA_NET + "\n" + ASA_VIA + "\n")
    assert [str(r) for r in routes(FW1)][-1] == "S 198.51.100.0/24 via 192.0.2.2, outside"
    for after in ("C        203.0.113.0 255.255.255.0 is directly connected, dmz\n", "\n" + ASA_VIA + "\n", ""):
        f = _write(saved, "FW1", ASA_CMD, ASA + ASA_NET + "\n" + after)
        with pytest.raises(ValueError) as e:
            routes(FW1)
        assert str(e.value) == (_m("M3", "FW1", ASA_CMD, 10, ASA_NET)
                                + f" Under --replay this answer is the saved file {f}."), after


def test_asa_g6_g7(saved: Path) -> None:
    """91.8 G8 with G6 and G7 on asa: a refused line right after the network line is M10 on that line; a via line
    whose row makes no route is M3, and the via line counts in MORE."""
    f = _write(saved, "FW1", ASA_CMD, ASA + ASA_NET + "\nsomething new\n")
    with pytest.raises(ValueError) as e:
        routes(FW1)
    assert str(e.value) == _m10(ASA_CMD, "asa", 11, "something new", f)
    f = _write(saved, "FW1", ASA_CMD, ASA + ASA_NET + "\n" + ASA.splitlines()[-1] + "\nsomething new\n")
    with pytest.raises(ValueError) as e:
        routes(FW1)  # an earlier network line alone still speaks when the layout stops later (G1)
    assert str(e.value) == _m("M3", "FW1", ASA_CMD, 10, ASA_NET) + f" Under --replay this answer is the saved file {f}."
    f = _write(saved, "FW1", ASA_CMD, ASA + ASA_NET + "\n           [1/0] via 192.0.2.300, outside\n")
    with pytest.raises(ValueError) as e:
        routes(FW1)
    assert str(e.value) == (_m("M3", "FW1", ASA_CMD, 10, ASA_NET, ", and 1 more")
                            + f" Under --replay this answer is the saved file {f}.")
