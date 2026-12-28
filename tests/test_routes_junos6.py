"""Step 1c of 0.4.0: Junos routes on both families from the XML (DESIGN.md 91.10 section 3, cases X120 to X130).
Saved answers only (replay); nothing connects. The answers are those of tests/junos_real, or made from them."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import device
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import routes
from bogolang.snapshot import VrfError

REAL = Path(__file__).parent / "junos_real"
SW = Device(name="sw1", ip=IP("192.0.2.14"), platform="junos")
GLOBAL = "show route active-path | display xml"
V4A, V6A = (f"show route active-path table BOGO-A.inet{x}.0 | display xml" for x in ("", "6"))
IPV4 = ["Static 0.0.0.0/0 via 192.0.2.1, fxp0.0", "Direct 192.0.2.0/24 is directly connected, fxp0.0",
        "Local 192.0.2.14/32 is directly connected, fxp0.0",
        "Local 192.0.2.1/32 rejects the traffic: the sender is told it cannot be reached",
        "Direct 198.51.100.0/24 is directly connected, irb.10", "Local 198.51.100.1/32 is directly connected, irb.10",
        "Static 203.0.113.0/24 discards the traffic"]
IPV6 = ["Local fe80::be24:11ff:fef8:f970/128 is directly connected, fxp0.0", "INET6 ff02::2/128 has no next hop"]
TAIL = ". The IPv4 table is given; an IPv6 lookup on it is an error."


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def put(folder: Path, command: str, text: str) -> Path:
    f = folder / SW.name / f"{device._slug(command)}.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("utf-8"))
    return f


def real(name: str) -> str:
    return (REAL / name).read_bytes().decode("utf-8")


def sent() -> list[str]:
    return [r.command for r in device.record()]


def m33(err: str, vrf: str = "") -> list[str]:
    head = f"warning: sw1: the IPv6 routing table{f" of the vrf '{vrf}'" if vrf else ''} was not read: "
    return [x for x in err.splitlines() if x.startswith(head)]


def table6(name: str, rts: str) -> str:
    return (f"<rpc-reply>\n<route-information>\n<route-table>\n<table-name>{name}</table-name>\n{rts}"
            "</route-table>\n</route-information>\n</rpc-reply>\n")


def rt(dest: str, protocol: str = "Direct", via: str = "lo0.1") -> str:
    return (f"<rt><rt-destination>{dest}</rt-destination><rt-entry><current-active/><protocol-name>{protocol}"
            f"</protocol-name><preference>0</preference><nh><selected-next-hop/><via>{via}</via></nh></rt-entry></rt>\n")


GOOD6 = table6("BOGO-A.inet6.0", rt("2001:db8:0:a::/64"))


def test_x120_global_both_families(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(saved, GLOBAL, real("show_route_active_path_display_xml.txt"))
    t = routes(SW)
    assert [str(r) for r in t] == IPV4 + IPV6
    assert t.families == (4, 6) and t.ipv6_unread == ""
    assert capsys.readouterr().err == "" and sent() == [GLOBAL]


def test_x121_lookups(saved: Path) -> None:
    put(saved, GLOBAL, real("show_route_active_path_display_xml.txt"))
    t = routes(SW)
    hit = t.lookup(IP("ff02::2"))
    assert hit is not None and hit.next_hop is None and hit.interface == "" and "receives" not in str(hit)
    assert t.lookup(IP("2001:db8::1")) is None
    local = t.lookup(IP("fe80::be24:11ff:fef8:f970"))  # a link-local lookup finds its /128 (1c-3)
    assert local is not None and local.interface == "fxp0.0"
    assert [str(r) for r in t.ipv4] == IPV4


def test_x122_inet6_route_not_read(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = real("show_route_active_path_display_xml.txt")
    entry = base[base.index("<rt-entry>", base.index("ff02::2/128")):base.index("</rt-entry>", base.index("ff02::2/128"))]
    for text, dest in ((base.replace(entry + "</rt-entry>", ""), "ff02::2/128"),
                       (base.replace("<rt-destination>ff02::2/128", "<rt-destination>192.0.2.0/24"), "192.0.2.0/24")):
        f = put(saved, GLOBAL, text)
        t = routes(SW)
        why = (f"the table inet6.0 of the answer to '{GLOBAL}' holds a route Bogolang cannot read, destination "
               f"'{dest}'; under --replay this answer is the saved file {f}")
        assert [str(r) for r in t] == IPV4 and t.families == (4,) and t.ipv6_unread == why
        assert m33(capsys.readouterr().err) == [f"warning: sw1: the IPv6 routing table was not read: {why}{TAIL}"]
        with pytest.raises(ValueError, match="was not read for IPv6: the table inet6.0 of the answer"):
            t.lookup(IP("2001:db8::1"))


def test_x123_inet_route_not_read_fails(saved: Path) -> None:
    base = real("show_route_active_path_display_xml.txt")
    at = base.index("203.0.113.0/24")
    put(saved, GLOBAL, base[:base.index("<rt-entry>", at)] + base[base.index("</rt-entry>", at) + 11:])
    with pytest.raises(ValueError, match="with a route of the table inet.0 that Bogolang cannot read, destination "
                                         "'203.0.113.0/24'"):
        routes(SW)


def test_x124_no_inet6_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = real("show_route_active_path_display_xml.txt")
    start = base.index("<route-table>", base.index("inet.0"))  # the second table, inet6.0
    f = put(saved, GLOBAL, base[:start] + base[base.index("</route-table>", start) + 14:])
    t = routes(SW)
    why = f"the answer to '{GLOBAL}' holds no table inet6.0; under --replay this answer is the saved file {f}"
    assert t.families == (4,) and t.ipv6_unread == why and [str(r) for r in t] == IPV4
    assert len(m33(capsys.readouterr().err)) == 1


def test_x125_vrf_both_parts(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(saved, V4A, real("vrf/table_BOGO-A.txt"))
    put(saved, V6A, GOOD6)
    t = routes(SW, vrf="BOGO-A")
    assert [str(r) for r in t] == ["Direct 192.0.2.129/32 is directly connected, lo0.1",
                                   "Static 203.0.113.128/25 discards the traffic",
                                   "Direct 2001:db8:0:a::/64 is directly connected, lo0.1"]
    assert t.families == (4, 6) and sent() == [V4A, V6A] and capsys.readouterr().err == ""


LAB6 = Path(__file__).parent / "ipv6_lab" / "vrf6"  # the masked lab answers of P7a (device SW1)
LAB_SW = Device(name="SW1", ip=IP("192.0.2.105"), platform="junos")
LAB_BOTH46 = ["Direct 192.0.2.162/32 is directly connected, lo0.62",
              "Direct 2001:db8:62::1/128 is directly connected, lo0.62",
              "Direct fe80::be24:110f:fcf8:f970/128 is directly connected, lo0.62", "INET6 ff02::2/128 has no next hop"]


def test_x126_lab_j2_form_is_no_ipv6_table(saved: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    # X126 as amended by P7a (2026-12-14) [PF105]: the J2 form of X.inet6.0 after the IPv4 proof is an instance with
    # no IPv6 table: its IPv4 rows, no IPv6 row, families (4, 6), no reason, nothing on standard error
    monkeypatch.setenv("BOGO_REPLAY", str(LAB6))
    t = routes(LAB_SW, vrf="BOGO-A")
    assert [str(r) for r in t] == ["Direct 192.0.2.129/32 is directly connected, lo0.1",
                                   "Static 203.0.113.128/25 discards the traffic"]
    assert t.families == (4, 6) and t.ipv6_unread == "" and capsys.readouterr().err == ""
    assert sent() == [V4A, V6A]
    assert t.lookup(IP("2001:db8::1")) is None  # no M19: the IPv6 part is read, and empty


def test_x125_lab_both_families(saved: Path, monkeypatch: pytest.MonkeyPatch,
                                capsys: pytest.CaptureFixture[str]) -> None:
    # X125 on the lab answers of BOTH46 (P7a): the IPv4 row, then three IPv6 rows, two record rows
    monkeypatch.setenv("BOGO_REPLAY", str(LAB6))
    t = routes(LAB_SW, vrf="BOTH46")
    assert [str(r) for r in t] == LAB_BOTH46
    assert t.families == (4, 6) and t.ipv6_unread == "" and capsys.readouterr().err == ""
    assert sent() == [f"show route active-path table BOTH46.inet{x}.0 | display xml" for x in ("", "6")]


def test_x126_made_up_j2_form(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # the J2 form of tests/junos_real (a route-information with a comment only) reads the same way (P7a)
    put(saved, V4A, real("vrf/table_BOGO-A.txt"))
    put(saved, V6A, real("vrf/table_mgmt_junos_empty.txt"))
    t = routes(SW, vrf="BOGO-A")
    assert len(t) == 2 and t.families == (4, 6) and t.ipv6_unread == "" and capsys.readouterr().err == ""


class _Session:
    """A session that answers from a table, for the close() rule (C5) and the 4.8 warnings. Nothing connects."""

    def __init__(self, d: Device, answers: dict[str, str], closing: list[str], fail: bool) -> None:
        self.d, self.answers, self.closing, self.fail = d, answers, closing, fail

    def show(self, command: str) -> device.Output:
        return device.Output(self.answers[command], command, self.d)

    def _read(self, command: str, warn: bool = True) -> device.Output:
        return self.show(command)

    def close(self) -> None:
        self.closing.append("close")
        if self.fail:
            raise OSError("the link went down")


def fake(monkeypatch: pytest.MonkeyPatch, answers: dict[str, str], fail: bool = False) -> list[str]:
    from bogolang import routes as module
    closing: list[str] = []
    monkeypatch.delenv("BOGO_REPLAY", raising=False)  # the session is this table, not a folder
    monkeypatch.setattr(module, "ssh", lambda d: _Session(d, answers, closing, fail))
    return closing


def test_c5_close_error_after_a_good_ipv6_read_is_raised(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # C5 [C-close-ok-swallow]: as the with ssh(...) block of 0.3.0, a close() error after a read that worked is raised
    for v6 in (GOOD6, real("vrf/table_mgmt_junos_empty.txt")):  # a table, and the J2 form (P7a)
        closing = fake(monkeypatch, {V4A: real("vrf/table_BOGO-A.txt"), V6A: v6}, fail=True)
        with pytest.raises(OSError, match="the link went down"):
            routes(SW, vrf="BOGO-A")
        assert closing == ["close"]


def test_c5_close_error_after_an_ipv6_failure_is_added(saved: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    # C5 [C-close-bad-raise]: after an IPv6 failure the close() error is added to the reason (G8, as on ios)
    closing = fake(monkeypatch, {V4A: real("vrf/table_BOGO-A.txt"), V6A: real("vrf/table_NOPE-X_error.txt")}, fail=True)
    t = routes(SW, vrf="BOGO-A")
    why = (f"the answer to '{V6A}' is not a route table 'BOGO-A.inet6.0' Bogolang reads: it says 'No routing tables "
           "matching specification'; closing the session then failed: OSError: the link went down")
    assert t.families == (4,) and t.ipv6_unread == why and len(t) == 2 and closing == ["close"]
    assert m33(capsys.readouterr().err, "BOGO-A") == [
        f"warning: sw1: the IPv6 routing table of the vrf 'BOGO-A' was not read: {why}{TAIL}"]


def test_c5_session_closed_when_the_vrf_is_not_proved(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # [C-close-err-none]: a VrfError of the IPv4 proof closes the session once, then goes through
    v4 = "show route active-path table bogo-a.inet.0 | display xml"
    closing = fake(monkeypatch, {v4: real("vrf/table_BOGO-A.txt")})
    with pytest.raises(VrfError):
        routes(SW, vrf="bogo-a")
    assert closing == ["close"]


def test_48_two_warnings_under_save_replay(saved: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    # 90.48 4.8 under --save-replay [C-saved-off]: two vrf names that share their saved files give two warning lines,
    # one for the X.inet.0 file and one for the X.inet6.0 file (accepted 2026-12-14, 91.10 section 10 item 12)
    from bogolang import snapshot
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(saved))
    monkeypatch.setattr(snapshot, "_SAVED", {})
    answers = {}
    for name in ("red-1", "red_1"):
        v4, v6 = (f"show route active-path table {name}.inet{x}.0 | display xml" for x in ("", "6"))
        answers[v4] = real("vrf/table_BOGO-A.txt").replace("BOGO-A", name)
        answers[v6] = GOOD6.replace("BOGO-A", name)
    fake(monkeypatch, answers)
    assert len(routes(SW, vrf="red-1")) == 3
    assert capsys.readouterr().err == ""
    assert len(routes(SW, vrf="red_1")) == 3
    lines = capsys.readouterr().err.splitlines()
    assert lines == [
        f"warning: the saved answer {saved / 'sw1' / f'show_route_active_path_table_red_1_inet{x}_0_display_xml.txt'} "
        "of the vrf 'red_1' replaces the one of the vrf 'red-1' written in this run: two vrf names share one saved "
        "file when they differ only by case or by signs other than a to z and 0 to 9. Under --replay the vrf 'red-1' "
        "may then be refused." for x in ("", "6")]


J3_EMPTY = ("<rpc-reply>\n<route-table-error><route-table-error-str></route-table-error-str></route-table-error>\n"
            "</rpc-reply>\n")


@pytest.mark.parametrize("answer, why", [
    (real("vrf/table_NOPE-X_error.txt"), "it says 'No routing tables matching specification'"),  # X127, J3
    ("error: syntax error\n", "it said 'error: syntax error'"),  # X127, not the XML asked
    # X127, not the XML asked inside an rpc-reply: the words of junosxml.reply, never empty (C-notxml-empty)
    ("<rpc-reply>\n<instance-information/>\n</rpc-reply>\n", "the answer has no <route-information>"),
    (J3_EMPTY, "it said nothing"),  # J3 with no text: the words of the IPv4 sentence, not "it says ''" (R8)
    (table6("Y.inet6.0", rt("2001:db8::/64")), "it holds the table 'Y.inet6.0'"),  # X128
    (table6("Y.inet6.0", rt("2001:db8::/64")).replace(
        "</route-information>", "<route-table><table-name>Z.inet6.0</table-name></route-table></route-information>"),
     "it holds the tables 'Y.inet6.0', 'Z.inet6.0'"),
    # X128: two tables of one other name are named once (C-names-dup)
    (table6("Y.inet6.0", rt("2001:db8::/64")).replace(
        "</route-information>", "<route-table><table-name>Y.inet6.0</table-name></route-table></route-information>"),
     "it holds the table 'Y.inet6.0'"),
    # C3: a route-information with other names speaks before a route-table-error in the same answer (C-J3-first)
    (table6("Y.inet6.0", rt("2001:db8::/64")).replace(
        "</rpc-reply>", "<route-table-error><route-table-error-str>No routing tables matching specification"
                        "</route-table-error-str></route-table-error>\n</rpc-reply>"),
     "it holds the table 'Y.inet6.0'"),
    # P7a: a route-information with no table is J2 only when no route-table-error is there too
    (real("vrf/table_mgmt_junos_empty.txt").replace(
        "</rpc-reply>", "<route-table-error><route-table-error-str>No routing tables matching specification."
                        "</route-table-error-str></route-table-error>\n</rpc-reply>"),
     "it says 'No routing tables matching specification'"),
], ids=["X127-J3", "X127-not-xml", "X127-not-route-information", "X127-J3-empty", "X128-one", "X128-two",
        "X128-one-name-twice", "C3-info-first", "J2-with-error"])
def test_x126_to_x128_vrf_ipv6_not_read(saved: Path, capsys: pytest.CaptureFixture[str], answer: str, why: str) -> None:
    put(saved, V4A, real("vrf/table_BOGO-A.txt"))
    f = put(saved, V6A, answer)
    t = routes(SW, vrf="BOGO-A")
    reason = (f"the answer to '{V6A}' is not a route table 'BOGO-A.inet6.0' Bogolang reads: {why}; under --replay "
              f"this answer is the saved file {f}")
    assert t.families == (4,) and t.ipv6_unread == reason and len(t) == 2  # never another table's rows
    assert m33(capsys.readouterr().err, "BOGO-A") == [
        f"warning: sw1: the IPv6 routing table of the vrf 'BOGO-A' was not read: {reason}{TAIL}"]
    assert sent() == [V4A, V6A]


def test_x122_vrf_route_not_read(saved: Path) -> None:
    put(saved, V4A, real("vrf/table_BOGO-A.txt"))
    f = put(saved, V6A, table6("BOGO-A.inet6.0", rt("192.0.2.0/24")))
    t = routes(SW, vrf="BOGO-A")
    assert t.ipv6_unread == (f"the table BOGO-A.inet6.0 of the answer to '{V6A}' holds a route Bogolang cannot read, "
                             f"destination '192.0.2.0/24'; under --replay this answer is the saved file {f}")


def test_x129_old_replay_folder(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(saved, V4A, real("vrf/table_BOGO-A.txt"))
    t = routes(SW, vrf="BOGO-A")
    need = saved / "sw1" / f"{device._slug(V6A)}.txt"
    assert t.families == (4,) and t.ipv6_unread == (
        f"there is no saved answer for '{V6A}' under --replay (the file needed is {need}; save the answers again "
        "with --save-replay to see the IPv6 routes)")
    assert sent() == [V4A] and len(m33(capsys.readouterr().err, "BOGO-A")) == 1


def test_g8_a_failed_read_is_u6(saved: Path) -> None:
    put(saved, V4A, real("vrf/table_BOGO-A.txt"))
    (saved / "sw1" / f"{device._slug(V6A)}.txt").mkdir()  # a folder in place of the file: the read fails
    t = routes(SW, vrf="BOGO-A")
    assert t.families == (4,) and t.ipv6_unread.startswith(f"reading '{V6A}' failed: ")


@pytest.mark.parametrize("name, vrf", [("table_BOGO-A.txt", "bogo-a"), ("table_mgmt_junos_empty.txt", "BOGO-A"),
                                       ("table_NOPE-X_error.txt", "BOGO-A")], ids=["J1", "J2", "J3"])
def test_x130_vrf_not_proved(saved: Path, name: str, vrf: str) -> None:
    v4, v6 = (f"show route active-path table {vrf}.inet{x}.0 | display xml" for x in ("", "6"))
    put(saved, v4, real(f"vrf/{name}"))
    put(saved, v6, GOOD6.replace("BOGO-A", vrf))  # there, and never read after J1 or J3
    if name == "table_mgmt_junos_empty.txt":  # changed 2026-12-15 (DESIGN.md 91.16, 1f-3, X130 note): J2 now
        t = routes(SW, vrf=vrf)  # sends the IPv6 proof, and a table named exactly as asked proves the instance
        assert t.families == (4, 6) and len(t) == len(t.ipv6) > 0 and sent() == [v4, v6]
        return
    with pytest.raises(VrfError):
        routes(SW, vrf=vrf)
    assert sent() == [v4]
