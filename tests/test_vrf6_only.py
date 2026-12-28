"""Step 1f-b of 0.4.0: a VRF that has IPv6 only, on ios, iosxe and junos (DESIGN.md 91.16; cases X156 to X162, X170,
X194 to X210). Saved answers only (replay), or a fake session; nothing connects.

The lab forms are the masked answers of tests/ipv6_lab/vrf6 (R1, SW1, and R1-lower, SW1-lower for the name in other
letters). The snapshot and old-folder cases use made-up answers built from the seen forms, under the made-up device
names R9 and SW9 (91.16, 3.4): no lab file of one sitting is put beside a file of another as if both came from one
device."""
from __future__ import annotations

import re
from datetime import datetime, timezone
import shutil
from pathlib import Path
from typing import Any

import pytest

from bogolang import device, routes as routes_mod
from bogolang.device import Device, Output
from bogolang.net import IP
from bogolang.routes import routes, vrfs
from bogolang.snapshot import VrfError, load_snapshot, snapshot

HERE = Path(__file__).parent
V = HERE / "ipv6_lab" / "vrf6"
LAB4 = HERE / "routes6_golden" / "lab" / "R1"  # show ip route, vrf BLUE, show ipv6 route, vrf BLUE
LAB_R1 = HERE / "ipv6_lab" / "R1"  # cdp, show ip interface brief, running-config
SW_ANSWERS = HERE / "vrf_golden" / "answers" / "sw1"  # the forms of tests/junos_real: routes, lldp, interfaces, config
JREAL = HERE / "junos_real" / "vrf"
R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
R9 = Device(name="R9", ip=IP("192.0.2.9"), platform="iosxe")
SW1 = Device(name="SW1", ip=IP("192.0.2.11"), platform="junos")
SW9 = Device(name="SW9", ip=IP("192.0.2.19"), platform="junos")
N9 = Device(name="N9", ip=IP("192.0.2.29"), platform="nxos")
G = "show route active-path | display xml"
RETURNED = " snapshot() returned nothing."
SHARED = (" Two vrf names share one saved file when they differ only by case or by signs other than a to z and 0 to 9.")


def j(vrf: str, six: bool = False) -> str:
    return f"show route active-path table {vrf}.inet{'6' if six else ''}.0 | display xml"


def lab(*parts: str) -> str:
    return (V.joinpath(*parts)).read_bytes().decode("ascii")


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    answers = tmp_path / "answers"
    answers.mkdir()
    monkeypatch.setenv("BOGO_REPLAY", str(answers))
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-15T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])

    def no_live(*a: object, **k: object) -> None:
        raise AssertionError("the live transport was built in replay mode")

    monkeypatch.setattr(device, "_Live", no_live)
    return answers


def use(monkeypatch: pytest.MonkeyPatch, where: Path) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(where))
    return where


def put(root: Path, dev: str, command: str, text: str) -> Path:
    (root / dev).mkdir(parents=True, exist_ok=True)
    p = root / dev / f"{device._slug(command)}.txt"
    p.write_bytes(text.encode("utf-8"))
    return p


def path(root: Path, dev: str, command: str) -> Path:
    return root / dev / f"{device._slug(command)}.txt"


def sent() -> list[str]:
    return [e.command for e in device.record()]


def raised(f: Any) -> VrfError:
    with pytest.raises(VrfError) as e:
        f()
    return e.value


# --- the sentences (91.16, 2.6) ------------------------------------------------------------------------------------

def ios4(root: Path | None, dev: str, vrf: str, said: str) -> str:
    """90.48 4.5 b with M38, then the replay tail of the IPv4 file."""
    c = f"show ip route vrf {vrf}"
    return (f"{dev} has no vrf '{vrf}', or did not answer '{c}' with its table: the answer holds no line 'Routing Table: "
            f"{vrf}'. It said: '{said}'. vrfs(d) lists the vrfs of a device that have an IPv4 or an IPv6 table; a vrf "
            "name is case-sensitive." + (f" Under --replay this answer is the saved file {path(root, dev, c)}." if root
                                         else ""))


def m34(root: Path | None, dev: str, vrf: str, why: str, junos: bool = False, saved: bool = True) -> str:
    c = j(vrf, six=True) if junos else f"show ipv6 route vrf {vrf}"
    lead = f"hold the table '{vrf}.inet6.0'" if junos else f"prove an IPv6 table of the vrf '{vrf}'"
    tail = f"; under --replay it is the saved file {path(root, dev, c)}" if root and saved else ""
    return f" Nor does the answer to '{c}' {lead}: {why}{tail}."


def j2(root: Path | None, dev: str, vrf: str) -> str:
    return (f"{dev} answered '{j(vrf)}' with no table '{vrf}.inet.0' and no error: the routing instance '{vrf}' may "
            "exist with no IPv4 table, or with one that holds no route now. vrfs(d) lists the routing instances that "
            "have an IPv4 or an IPv6 table."
            + (f" Under --replay this answer is the saved file {path(root, dev, j(vrf))}." if root else ""))


def j3(root: Path | None, dev: str, vrf: str) -> str:
    return (f"{dev} has no routing instance '{vrf}' with an IPv4 table, or did not answer '{j(vrf)}' with its table: the "
            "answer is an error, not a table. It said: 'No routing tables matching specification'. vrfs(d) lists the "
            "routing instances that have an IPv4 or an IPv6 table.")


# === IOS and IOS-XE ================================================================================================

def test_x156_vrfs_lists_ipv6_alone(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, V)
    assert vrfs(R1) == ["BLUE", "MGMT", "V6ONLY"]  # NOAF, with no family, is not listed [PF116]
    assert sent() == ["show vrf"]


def test_x157_a_vrf_with_ipv6_only(folder: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture[str]) -> None:
    use(monkeypatch, V)
    t = routes(R1, vrf="V6ONLY")
    assert sent() == ["show ip route vrf V6ONLY", "show ipv6 route vrf V6ONLY"]
    assert [str(r) for r in t] == [
        "C 2001:db8:61::/64 is directly connected, Loopback61",
        "L 2001:db8:61::1/128 receives the traffic itself, Loopback61",
        "S 2001:db8:6100::/48 discards the traffic, Null0",
        "L ff00::/8 receives the traffic itself, Null0"]
    assert t.families == (4, 6) and t.ipv6_unread == "" and len(t) == 4 and len(t.ipv4) == 0
    assert t.ipv4.lookup(IP("192.0.2.1")) is None
    found = t.lookup(IP("2001:db8:61::5"))
    assert found is not None and found.protocol == "C"
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("vrf", ["NOAF", "NOSUCH"])
def test_x158_no_family_and_no_such_vrf(folder: Path, monkeypatch: pytest.MonkeyPatch, vrf: str) -> None:
    use(monkeypatch, V)
    e = raised(lambda: routes(R1, vrf=vrf))
    assert str(e) == (ios4(V, "R1", vrf, f"% IP routing table vrf {vrf} does not exist")
                      + m34(V, "R1", vrf, f"it said '% IPv6 routing table {vrf} does not exist'"))
    assert (e.device, e.vrf) == ("R1", vrf)
    assert sent() == [f"show ip route vrf {vrf}", f"show ipv6 route vrf {vrf}"]  # [PF127, PF121]


def test_x194_the_name_in_other_letters(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    low = use(monkeypatch, V / "R1-lower")
    e = raised(lambda: routes(R1, vrf="v6only"))
    assert str(e) == (ios4(low, "R1", "v6only", "% IP routing table vrf v6only does not exist")
                      + m34(low, "R1", "v6only", "it said '% IPv6 routing table v6only does not exist'"))
    assert sent() == ["show ip route vrf v6only", "show ipv6 route vrf v6only"]


CARET = "                         ^\n% Invalid input detected at '^' marker.\n"


@pytest.mark.parametrize("answer, said", [
    ("% IP routing table vrf OTHER does not exist\n", "% IP routing table vrf OTHER does not exist"),
    ("% IP routing table vrf V6ONLY does not exist\nsomething else\n", "% IP routing table vrf V6ONLY does not exist"),
    (CARET, None),
], ids=["other-name", "second-line", "refused"])
def test_x159_any_other_ipv4_answer_sends_nothing_ipv6(folder: Path, answer: str, said: str | None) -> None:
    put(folder, "R1", "show ip route vrf V6ONLY", answer)
    put(folder, "R1", "show ipv6 route vrf V6ONLY", lab("R1", "show_ipv6_route_vrf_v6only.txt"))  # never read
    e = raised(lambda: routes(R1, vrf="V6ONLY"))
    if said is None:  # part a0: a refusal carries no hint
        assert str(e) == ("R1 refused 'show ip route vrf V6ONLY': % Invalid input detected at '^' marker. The table "
                          "of the vrf 'V6ONLY' could not be read. Under --replay this answer is the saved file "
                          f"{path(folder, 'R1', 'show ip route vrf V6ONLY')}.")
    else:
        assert str(e) == ios4(folder, "R1", "V6ONLY", said)
    assert sent() == ["show ip route vrf V6ONLY"]  # [PF70]


@pytest.mark.parametrize("answer, why", [
    (lambda t: t.replace("IPv6 Routing Table - V6ONLY - 4", "IPv6 Routing Table - V6Only - 4"),
     "its first header names the vrf 'V6Only'"),
    (lambda t: "", "it was empty"),
    (lambda t: "\n  \n", "it was empty"),
], ids=["other-letters", "empty", "blank"])
def test_x195_a_header_in_other_letters_or_nothing(folder: Path, answer: Any, why: str) -> None:
    put(folder, "R1", "show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt"))
    put(folder, "R1", "show ipv6 route vrf V6ONLY", answer(lab("R1", "show_ipv6_route_vrf_v6only.txt")))
    e = raised(lambda: routes(R1, vrf="V6ONLY"))
    assert str(e) == (ios4(folder, "R1", "V6ONLY", "% IP routing table vrf V6ONLY does not exist")
                      + m34(folder, "R1", "V6ONLY", why))  # [PF115]


def test_x196_proved_and_not_read_whole(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    six = lab("R1", "show_ipv6_route_vrf_v6only.txt")
    assert six.count("via Null0, receive") == 1
    put(folder, "R1", "show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt"))
    p = put(folder, "R1", "show ipv6 route vrf V6ONLY", six.replace("via Null0, receive", "via Null0, recv"))
    t = routes(R1, vrf="V6ONLY")
    why = ("line 20 of the answer to 'show ipv6 route vrf V6ONLY' is a line Bogolang does not read in an IPv6 routing "
           f"table: '     via Null0, recv'; under --replay this answer is the saved file {p}")
    assert len(t) == 0 and t.families == (4,) and t.ipv6_unread == why  # R-FB1 [PF120]
    assert capsys.readouterr().err.splitlines() == [
        f"warning: R1: the IPv6 routing table of the vrf 'V6ONLY' was not read: {why}. The IPv4 table is given; an "
        "IPv6 lookup on it is an error."]
    assert sent() == ["show ip route vrf V6ONLY", "show ipv6 route vrf V6ONLY"]
    with pytest.raises(ValueError, match="was not read for IPv6"):
        t.lookup(IP("2001:db8:61::1"))


LOG = "*Dec 14 06:02:11.123: %SYS-5-CONFIG_I: Configured from console by console"


def test_x197_blank_and_log_lines(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(folder, "R1", "show ip route vrf V6ONLY", f"\n{LOG}\n% IP routing table vrf V6ONLY does not exist\n\n")
    lines = lab("R1", "show_ipv6_route_vrf_v6only.txt").splitlines()
    put(folder, "R1", "show ipv6 route vrf V6ONLY", "\n".join([lines[0], LOG, *lines[1:]]) + "\n")
    t = routes(R1, vrf="V6ONLY")
    assert len(t) == 4 and t.families == (4, 6)  # [PF125]
    assert capsys.readouterr().err.splitlines() == [  # M9 for the IPv6 answer only
        "warning: R1 printed a log message inside its answer to 'show ipv6 route vrf V6ONLY', line 2; it is not part "
        f"of the table: '{LOG}'"]


class _Fake:
    """A session that answers the IPv4 sentence, then raises on the second command."""

    def __init__(self, d: Device, error: BaseException) -> None:
        self.device, self.error, self.closed = d, error, 0

    def show(self, command: str) -> Output:
        device._RECORD.append(device.RecordEntry(self.device.name, command, datetime.now(timezone.utc), 0.0, True, ""))
        return Output("% IP routing table vrf V6ONLY does not exist\n", command, self.device)

    def _read(self, command: str, warn: bool = True) -> Output:
        raise self.error

    def close(self) -> None:
        self.closed += 1


@pytest.mark.parametrize("error", [OSError("gone."), OSError("gone..")])
def test_x198_the_ipv6_read_fails(folder: Path, monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
    monkeypatch.delenv("BOGO_REPLAY")
    fake = _Fake(R1, error)
    monkeypatch.setattr(routes_mod, "ssh", lambda d: fake)
    e = raised(lambda: routes(R1, vrf="V6ONLY"))
    assert str(e) == (ios4(None, "R1", "V6ONLY", "% IP routing table vrf V6ONLY does not exist")
                      + " Nor does the answer to 'show ipv6 route vrf V6ONLY' prove an IPv6 table of the vrf 'V6ONLY': "
                        "reading it failed: OSError: gone.")  # one full stop at the end [PF126]
    assert fake.closed == 1


def test_x198_keyboard_interrupt_goes_through(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BOGO_REPLAY")
    fake = _Fake(R1, KeyboardInterrupt())
    monkeypatch.setattr(routes_mod, "ssh", lambda d: fake)
    with pytest.raises(KeyboardInterrupt):
        routes(R1, vrf="V6ONLY")
    assert fake.closed == 1


@pytest.mark.parametrize("name, hint", [
    ("default", " The global table is read with routes(d), with no vrf."),
    ("global", " The global table is read with routes(d), with no vrf."),
    ("all", " vrfs(d) lists the vrfs; read each with its own name."),
])
def test_x209_global_names_never_get_the_proof(folder: Path, name: str, hint: str) -> None:
    c = f"show ip route vrf {name}"
    p = put(folder, "R9", c, f"% IP routing table vrf {name} does not exist\n")
    put(folder, "R9", f"show ipv6 route vrf {name}", (LAB4 / "show_ipv6_route.txt").read_bytes().decode("ascii"))
    e = raised(lambda: routes(R9, vrf=name))
    assert str(e) == (ios4(None, "R9", name, f"% IP routing table vrf {name} does not exist") + hint
                      + f" Under --replay this answer is the saved file {p}.")
    assert sent() == [c]  # [PF124]


def test_x206_nxos_keeps_its_words(folder: Path) -> None:
    c = "show ip route vrf NOSUCH"
    p = put(folder, "N9", c, "% VRF NOSUCH not found\n")
    put(folder, "N9", "show ipv6 route vrf NOSUCH", "% IPv6 routing table NOSUCH does not exist\n")
    e = raised(lambda: routes(N9, vrf="NOSUCH"))
    assert str(e) == ("N9 has no vrf 'NOSUCH', or did not answer 'show ip route vrf NOSUCH' with its table: the answer "
                      "holds no line 'IP Route Table for VRF \"NOSUCH\"'. It said: '% VRF NOSUCH not found'. vrfs(d) "
                      "lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive. Under --replay "
                      f"this answer is the saved file {p}.")  # the old hint, no M34 [PF121]
    assert sent() == [c]


# === Junos =========================================================================================================

def test_x160_vrfs_lists_inet6_alone(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, V)
    assert vrfs(SW1) == ["BOGO-A", "BOGO-B", "BOTH46", "V6ONLY"]  # [PF116]


def test_x161_an_instance_with_ipv6_only(folder: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    use(monkeypatch, V)
    t = routes(SW1, vrf="V6ONLY")
    assert [str(r) for r in t] == [
        "Direct 2001:db8:61::1/128 is directly connected, lo0.61",
        "Static 2001:db8:6100::/48 discards the traffic",
        "Direct fe80::be24:110f:fcf8:f970/128 is directly connected, lo0.61",
        "INET6 ff02::2/128 has no next hop"]  # never a receive row (PF79)
    assert t.families == (4, 6) and t.ipv6_unread == "" and len(t.ipv4) == 0
    assert sent() == [j("V6ONLY"), j("V6ONLY", six=True)]
    assert capsys.readouterr().err == ""


J2 = "show_route_active_path_table_v6only_inet_0_display_xml.txt"


@pytest.mark.parametrize("answer, why", [
    (lab("SW1", "show_route_active_path_table_bogo_a_inet6_0_display_xml.txt"), "it holds no table"),
    (lab("SW1", "show_route_active_path_table_nosuch_inet6_0_display_xml.txt"),
     "it says 'No routing tables matching specification'"),
    ("", "the answer is not complete XML"),
    ('<rpc-reply><route-information><route-table><table-name>Y.inet6.0</table-name></route-table><route-table>'
     '<table-name>Z.inet6.0</table-name><rt><rt-destination>2001:db8::/32</rt-destination></rt></route-table>'
     '</route-information></rpc-reply>', "it holds the tables 'Y.inet6.0', 'Z.inet6.0'"),
], ids=["J2-J2", "J2-J3", "J2-not-xml", "J2-other-tables"])
def test_x162_j2_then_no_proof(folder: Path, answer: str, why: str) -> None:
    # made up from the seen forms: J/04 for V6X.inet.0, then the answer of the case for V6X.inet6.0
    put(folder, "SW9", j("V6X"), lab("SW1", J2))
    put(folder, "SW9", j("V6X", six=True), answer)
    e = raised(lambda: routes(SW9, vrf="V6X"))
    assert str(e) == j2(folder, "SW9", "V6X") + m34(folder, "SW9", "V6X", why, junos=True)  # [PF127]
    assert sent() == [j("V6X"), j("V6X", six=True)]


def test_x199_junos_name_in_other_letters(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    low = use(monkeypatch, V / "SW1-lower")
    e = raised(lambda: routes(SW1, vrf="v6only"))
    hint = " Junos matched the name in other letters: the instance is 'V6ONLY'. To read it, write routes(d, vrf=\"V6ONLY\")."
    assert str(e) == (j2(low, "SW1", "v6only") + m34(low, "SW1", "v6only", "it holds the table 'V6ONLY.inet6.0'",
                                                     junos=True) + hint + SHARED)  # [PF114]
    assert sent() == [j("v6only"), j("v6only", six=True)]


def test_x199_junos_name_in_other_letters_in_a_snapshot(folder: Path) -> None:
    put(folder, "SW9", G, (SW_ANSWERS / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8"))
    put(folder, "SW9", j("v6only"), lab("SW1-lower", "SW1", J2))
    put(folder, "SW9", j("v6only", six=True),
        lab("SW1-lower", "SW1", "show_route_active_path_table_v6only_inet6_0_display_xml.txt"))
    e = raised(lambda: snapshot(SW9, vrfs=["v6only"]))
    hint = " Junos matched the name in other letters: the instance is 'V6ONLY'. To read it, write routes(d, vrf=\"V6ONLY\")."
    assert str(e) == (j2(folder, "SW9", "v6only") + m34(folder, "SW9", "v6only", "it holds the table 'V6ONLY.inet6.0'",
                                                        junos=True) + hint + SHARED + RETURNED)
    assert sent() == [G, j("v6only"), j("v6only", six=True)]


@pytest.mark.parametrize("name", ["default", "global"])
def test_x210_junos_global_names_never_get_the_proof(folder: Path, name: str) -> None:
    put(folder, "SW9", j(name), lab("SW1", J2))
    put(folder, "SW9", j(name, six=True),
        lab("SW1", "show_route_active_path_table_v6only_inet6_0_display_xml.txt").replace("V6ONLY", name))
    e = raised(lambda: routes(SW9, vrf=name))
    assert str(e) == (j2(None, "SW9", name) + " The global table is read with routes(d), with no vrf. Under --replay "
                      f"this answer is the saved file {path(folder, 'SW9', j(name))}.")
    assert sent() == [j(name)]  # [PF124]


def test_x210_master_keeps_j3(folder: Path) -> None:
    put(folder, "SW9", j("master"), (JREAL / "table_master_error.txt").read_text(encoding="utf-8"))
    put(folder, "SW9", j("master", six=True), lab("SW1", "show_route_active_path_table_v6only_inet6_0_display_xml.txt"))
    e = raised(lambda: routes(SW9, vrf="master"))
    assert str(e).startswith("SW9 has no routing instance 'master' with an IPv4 table")
    assert str(e).endswith("vrfs(d) lists the routing instances that have an IPv4 or an IPv6 table. The global table is "
                           f"read with routes(d), with no vrf. Under --replay this answer is the saved file "
                           f"{path(folder, 'SW9', j('master'))}.")
    assert "Nor does" not in str(e) and sent() == [j("master")]


def test_x200_no_such_instance_is_j3(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, V)  # the folder holds NOSUCH.inet6.0 too: it is never read after J3
    e = raised(lambda: routes(SW1, vrf="NOSUCH"))
    assert str(e) == j3(V, "SW1", "NOSUCH") + f" Under --replay this answer is the saved file {path(V, 'SW1', j('NOSUCH'))}."
    assert sent() == [j("NOSUCH")]  # [PF70, PF113, PF121]


def test_x201_proved_and_not_read_whole(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    six = lab("SW1", "show_route_active_path_table_v6only_inet6_0_display_xml.txt")
    cut = re.sub(r"<rt-entry>.*?</rt-entry>\s*", "", six, count=1, flags=re.DOTALL)
    assert cut != six
    put(folder, "SW9", j("V6ONLY"), lab("SW1", J2))
    p = put(folder, "SW9", j("V6ONLY", six=True), cut)
    t = routes(SW9, vrf="V6ONLY")
    why = (f"the table V6ONLY.inet6.0 of the answer to '{j('V6ONLY', six=True)}' holds a route Bogolang cannot read, "
           f"destination '2001:db8:61::1/128'; under --replay this answer is the saved file {p}")
    assert len(t) == 0 and t.families == (4,) and t.ipv6_unread == why  # [PF120]
    assert capsys.readouterr().err.splitlines() == [
        f"warning: SW9: the IPv6 routing table of the vrf 'V6ONLY' was not read: {why}. The IPv4 table is given; an "
        "IPv6 lookup on it is an error."]


# === Snapshot ======================================================================================================

def text_of(p: Path) -> str:
    return p.read_bytes().decode("ascii")


def r9(root: Path) -> None:
    """The ten made-up answers of X170 (91.16, 3.4), one per command, device R9."""
    ifs = text_of(LAB_R1 / "show_ip_interface_brief.txt").rstrip("\r\n") + "\n" + (
        "Loopback61             unassigned      YES unset  up                    up      \n"
        "Tunnel61               unassigned      YES unset  up                    down    \n")
    for c, t in [("show ip route", text_of(LAB4 / "show_ip_route.txt")),
                 ("show ip route vrf BLUE", text_of(LAB4 / "show_ip_route_vrf_blue.txt")),
                 ("show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt")),
                 ("show ipv6 route vrf V6ONLY", lab("R1", "show_ipv6_route_vrf_v6only.txt")),
                 ("show cdp neighbors detail", text_of(LAB_R1 / "show_cdp_neighbors_detail.txt")),
                 ("show ip interface brief", ifs),
                 ("show running-config", text_of(LAB_R1 / "show_running_config.txt")),
                 ("show ipv6 route", text_of(LAB4 / "show_ipv6_route.txt")),
                 ("show ipv6 interface brief", lab("R1", "show_ipv6_interface_brief.txt")),
                 ("show ipv6 route vrf BLUE", text_of(LAB4 / "show_ipv6_route_vrf_blue.txt"))]:
        put(root, "R9", c, t)


X170 = ["show ip route", "show ip route vrf BLUE", "show ip route vrf V6ONLY", "show ipv6 route vrf V6ONLY",
        "show cdp neighbors detail", "show ip interface brief", "show running-config", "show ipv6 route",
        "show ipv6 interface brief", "show ipv6 route vrf BLUE"]


def test_x170_snapshot_with_a_vrf_with_ipv6_only(folder: Path, tmp_path: Path,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    r9(folder)
    s = snapshot(R9, vrfs=["BLUE", "V6ONLY"])
    assert sent() == X170  # the proof at the vrf's place, never sent again [PF117]
    assert s.families == (4, 6) and s.ipv6_unread == ""
    v6 = s.vrf_routes["V6ONLY"]
    assert len(v6) == 4 and all(r["vrf"] == "V6ONLY" and ":" in r["network"] for r in v6)
    assert capsys.readouterr().err == ""
    s.save(str(tmp_path / "s.json"))
    assert '"version": 3' in (tmp_path / "s.json").read_text(encoding="utf-8")
    assert load_snapshot(str(tmp_path / "s.json")) == s
    assert [str(r) for r in routes(load_snapshot(str(tmp_path / "s.json")), vrf="V6ONLY")][0] == (
        "C 2001:db8:61::/64 is directly connected, Loopback61")


def test_x202_an_earlier_ipv6_part_not_read(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r9(folder)
    put(folder, "R9", "show ipv6 route", CARET)
    s = snapshot(R9, vrfs=["BLUE", "V6ONLY"])
    assert sent() == X170[:8]  # [PF118]
    why = "the device refused 'show ipv6 route': % Invalid input detected at '^' marker"
    assert s.families == (4,) and s.ipv6_unread == why and s.vrf_routes["V6ONLY"] == []
    assert capsys.readouterr().err.splitlines() == [
        f"warning: R9: snapshot(): the IPv6 part was not read: {why}. The snapshot holds the IPv4 part only."]


def test_x207_the_vrfs_own_table_not_read_whole(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r9(folder)
    six = lab("R1", "show_ipv6_route_vrf_v6only.txt")
    p = put(folder, "R9", "show ipv6 route vrf V6ONLY", six.replace("via Null0, receive", "via Null0, recv"))
    s = snapshot(R9, vrfs=["V6ONLY", "BLUE"])
    assert sent() == [X170[i] for i in (0, 2, 3, 1, 4, 5, 6, 7, 8)]  # (10) is never sent [PF122]
    why = ("line 20 of the answer to 'show ipv6 route vrf V6ONLY' is a line Bogolang does not read in an IPv6 routing "
           f"table: '     via Null0, recv'; under --replay this answer is the saved file {p}")
    assert s.families == (4,) and s.ipv6_unread == why and s.vrf_routes["V6ONLY"] == []
    assert s.vrf_routes["BLUE"] and all("." in r["network"] for r in s.vrf_routes["BLUE"])
    assert capsys.readouterr().err.splitlines() == [  # M35 once, no M33
        f"warning: R9: snapshot(): the IPv6 part was not read: {why}. The snapshot holds the IPv4 part only."]


def sw9(root: Path) -> None:
    """The eight made-up answers of X203, device SW9."""
    for c, t in [(G, (SW_ANSWERS / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8")),
                 (j("V6ONLY"), lab("SW1", J2)),
                 (j("V6ONLY", six=True), lab("SW1", "show_route_active_path_table_v6only_inet6_0_display_xml.txt")),
                 (j("BOGO-A"), lab("SW1", "show_route_active_path_table_bogo_a_inet_0_display_xml.txt")),
                 ("show lldp neighbors detail | display xml",
                  (SW_ANSWERS / "show_lldp_neighbors_detail_display_xml.txt").read_text(encoding="utf-8")),
                 ("show interfaces terse | display xml",
                  (SW_ANSWERS / "show_interfaces_terse_display_xml.txt").read_text(encoding="utf-8")),
                 ("show configuration", (SW_ANSWERS / "show_configuration.txt").read_text(encoding="utf-8")),
                 (j("BOGO-A", six=True), lab("SW1", "show_route_active_path_table_bogo_a_inet6_0_display_xml.txt"))]:
        put(root, "SW9", c, t)


def test_x203_junos_snapshot_with_an_instance_with_ipv6_only(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sw9(folder)
    s = snapshot(SW9, vrfs=["V6ONLY", "BOGO-A"])
    assert sent() == [G, j("V6ONLY"), j("V6ONLY", six=True), j("BOGO-A"), "show lldp neighbors detail | display xml",
                      "show interfaces terse | display xml", "show configuration", j("BOGO-A", six=True)]  # [PF117]
    assert s.families == (4, 6)
    assert len(s.vrf_routes["V6ONLY"]) == 4 and all(":" in r["network"] for r in s.vrf_routes["V6ONLY"])
    assert s.vrf_routes["BOGO-A"] and all("." in r["network"] for r in s.vrf_routes["BOGO-A"])  # J2: no IPv6 row
    assert capsys.readouterr().err == ""


def test_x204_a_failed_proof_stops_the_snapshot_there(folder: Path) -> None:
    r9(folder)
    put(folder, "R9", "show ip route vrf NOSUCH", lab("R1", "show_ip_route_vrf_nosuch.txt"))
    put(folder, "R9", "show ipv6 route vrf NOSUCH", lab("R1", "show_ipv6_route_vrf_nosuch.txt"))
    e = raised(lambda: snapshot(R9, vrfs=["NOSUCH", "BLUE"]))
    assert str(e) == (ios4(folder, "R9", "NOSUCH", "% IP routing table vrf NOSUCH does not exist")
                      + m34(folder, "R9", "NOSUCH", "it said '% IPv6 routing table NOSUCH does not exist'") + RETURNED)
    assert sent() == ["show ip route", "show ip route vrf NOSUCH", "show ipv6 route vrf NOSUCH"]  # [PF123]


def test_x208_a_failed_junos_proof_stops_the_snapshot_there(folder: Path) -> None:
    sw9(folder)
    put(folder, "SW9", j("NOSUCH6"), lab("SW1", J2))
    put(folder, "SW9", j("NOSUCH6", six=True), lab("SW1", "show_route_active_path_table_bogo_a_inet6_0_display_xml.txt"))
    e = raised(lambda: snapshot(SW9, vrfs=["NOSUCH6"]))
    assert str(e) == j2(folder, "SW9", "NOSUCH6") + m34(folder, "SW9", "NOSUCH6", "it holds no table", junos=True) + RETURNED
    assert sent() == [G, j("NOSUCH6"), j("NOSUCH6", six=True)]  # [PF123]


# === Old replay folders (91.16, 2.8) ===============================================================================

SHOW_VRF = ("  Name                             Default RD                  Protocols   Interfaces\n"
            "  BLUE                             <not set>                   ipv4,ipv6   Et0/1.100\n"
            "  V6ONLY                           <not set>                   ipv6        Lo61\n")
INSTANCES = ('<rpc-reply><instance-information>'
             '<instance-core><instance-name>master</instance-name><instance-rib><irib-name>inet.0</irib-name>'
             '</instance-rib></instance-core>'
             '<instance-core><instance-name>V6ONLY</instance-name><instance-rib><irib-name>V6ONLY.inet6.0</irib-name>'
             '</instance-rib></instance-core>'
             '<instance-core><instance-name>BOGO-A</instance-name><instance-rib><irib-name>BOGO-A.inet.0</irib-name>'
             '</instance-rib></instance-core></instance-information></rpc-reply>')


def old_r9(root: Path) -> None:
    put(root, "R9", "show vrf", SHOW_VRF)
    put(root, "R9", "show ip route", text_of(LAB4 / "show_ip_route.txt"))
    put(root, "R9", "show ip route vrf BLUE", text_of(LAB4 / "show_ip_route_vrf_blue.txt"))


def old_sw9(root: Path) -> None:
    put(root, "SW9", "show route instance | display xml", INSTANCES)
    put(root, "SW9", G, (SW_ANSWERS / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8"))


def test_x205_form_a_ios(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old_r9(folder)
    assert vrfs(R9) == ["BLUE", "V6ONLY"]
    words = ("Replay mode has no saved output for 'show ip route vrf V6ONLY'. The file needed is "
             f"{path(folder, 'R9', 'show ip route vrf V6ONLY')}.")
    with pytest.raises(RuntimeError) as e:
        snapshot(R9, vrfs=vrfs(R9))
    assert type(e.value) is RuntimeError and str(e.value) == words  # [PF119]
    rows = [(x.command, x.ok) for x in device.record()]
    # "show vrf" twice: once for the assert of vrfs(d) above, once inside the call (X205 counts it once)
    assert rows == [("show vrf", True), ("show vrf", True), ("show ip route", True), ("show ip route vrf BLUE", True),
                    ("show ip route vrf V6ONLY", False)]
    capsys.readouterr()
    device._RECORD.clear()
    got = []
    with pytest.raises(RuntimeError) as e:
        for n in vrfs(R9):
            got.append(routes(R9, vrf=n))
    assert type(e.value) is RuntimeError and str(e.value) == words
    assert len(got) == 1 and got[0].families == (4,) and got[0].ipv6_unread.startswith("there is no saved answer")
    assert len([x for x in capsys.readouterr().err.splitlines() if "was not read" in x]) == 1  # U8, one M33


def test_x205_form_a_junos(folder: Path) -> None:
    old_sw9(folder)
    assert vrfs(SW9) == ["V6ONLY", "BOGO-A"]
    device._RECORD.clear()
    with pytest.raises(RuntimeError) as e:
        snapshot(SW9, vrfs=vrfs(SW9))
    assert type(e.value) is RuntimeError and str(e.value) == (
        f"Replay mode has no saved output for '{j('V6ONLY')}'. The file needed is {path(folder, 'SW9', j('V6ONLY'))}.")
    assert [(x.command, x.ok) for x in device.record()] == [
        ("show route instance | display xml", True), (G, True), (j("V6ONLY"), False)]


def test_x205_form_b(folder: Path) -> None:
    old_r9(folder)
    put(folder, "R9", "show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt"))
    e = raised(lambda: snapshot(R9, vrfs=vrfs(R9)))
    six = path(folder, "R9", "show ipv6 route vrf V6ONLY")
    assert str(e) == (ios4(folder, "R9", "V6ONLY", "% IP routing table vrf V6ONLY does not exist")
                      + m34(None, "R9", "V6ONLY", f"there is no saved answer for it under --replay (the file needed is "
                                                  f"{six})") + RETURNED)
    assert sent() == ["show vrf", "show ip route", "show ip route vrf BLUE", "show ip route vrf V6ONLY"]
    device._RECORD.clear()
    old_sw9(folder)
    put(folder, "SW9", j("V6ONLY"), lab("SW1", J2))
    e = raised(lambda: snapshot(SW9, vrfs=vrfs(SW9)))
    assert str(e) == (j2(folder, "SW9", "V6ONLY") + m34(
        None, "SW9", "V6ONLY", "there is no saved answer for it under --replay (the file needed is "
        f"{path(folder, 'SW9', j('V6ONLY', six=True))})", junos=True) + RETURNED)
    assert sent() == ["show route instance | display xml", G, j("V6ONLY")]


def test_x205_lab_folder_without_the_ipv6_file(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copy = folder / "copy"
    shutil.copytree(V / "R1", copy / "R1")
    (copy / "R1" / "show_ipv6_route_vrf_nosuch.txt").unlink()
    use(monkeypatch, copy)
    e = raised(lambda: routes(R1, vrf="NOSUCH"))
    assert str(e) == (ios4(copy, "R1", "NOSUCH", "% IP routing table vrf NOSUCH does not exist") + m34(
        None, "R1", "NOSUCH", "there is no saved answer for it under --replay (the file needed is "
        f"{path(copy, 'R1', 'show ipv6 route vrf NOSUCH')})"))
    assert sent() == ["show ip route vrf NOSUCH"]


def test_proof_answer_is_a_folder_under_replay(folder: Path) -> None:
    # M34 "reading it failed" for a saved answer that cannot be opened (91.7 ruling B12), with the replay tail
    put(folder, "R9", "show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt"))
    path(folder, "R9", "show ipv6 route vrf V6ONLY").mkdir()
    e = str(raised(lambda: routes(R9, vrf="V6ONLY")))
    assert " Nor does the answer to 'show ipv6 route vrf V6ONLY' prove an IPv6 table of the vrf 'V6ONLY': reading it " \
           "failed: " in e
    assert e.endswith(f"; under --replay it is the saved file {path(folder, 'R9', 'show ipv6 route vrf V6ONLY')}.")
    assert sent() == ["show ip route vrf V6ONLY"]


# === Fix round of 1f-b (2026-12-15): the gaps the planted faults of the review showed =============================

def test_m9_of_a_failed_ios_proof(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # R1 (M50): the proof fails, so the reader of 1b never reads the answer; the proof prints M9 itself (91.17 point 10)
    put(folder, "R1", "show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt"))
    put(folder, "R1", "show ipv6 route vrf V6ONLY", f"{LOG}\n% IPv6 routing table V6ONLY does not exist\n")
    e = raised(lambda: routes(R1, vrf="V6ONLY"))
    assert str(e) == (ios4(folder, "R1", "V6ONLY", "% IP routing table vrf V6ONLY does not exist")
                      + m34(folder, "R1", "V6ONLY", "it said '% IPv6 routing table V6ONLY does not exist'"))
    assert capsys.readouterr().err.splitlines() == [
        "warning: R1 printed a log message inside its answer to 'show ipv6 route vrf V6ONLY', line 1; it is not part "
        f"of the table: '{LOG}'"]


class _Answers:
    """A live session that answers each command from a dict; closed counts close()."""

    def __init__(self, d: Device, answers: dict[str, str]) -> None:
        self.device, self.answers, self.closed = d, answers, 0

    def show(self, command: str) -> Output:
        device._RECORD.append(device.RecordEntry(self.device.name, command, datetime.now(timezone.utc), 0.0, True, ""))
        return Output(self.answers[command], command, self.device)

    def _read(self, command: str, warn: bool = True) -> Output:
        return self.show(command)

    def close(self) -> None:
        self.closed += 1


def test_x199_junos_name_in_other_letters_in_a_live_snapshot(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # R2 (M44): live, the J1 hint ends the reason: no advice on a name typed wrong after it (1f-3 step 4)
    import bogolang.snapshot as snapshot_mod
    monkeypatch.delenv("BOGO_REPLAY")
    fake = _Answers(SW9, {
        G: (SW_ANSWERS / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8"),
        j("v6only"): lab("SW1-lower", "SW1", J2),
        j("v6only", six=True): lab("SW1-lower", "SW1", "show_route_active_path_table_v6only_inet6_0_display_xml.txt")})
    monkeypatch.setattr(snapshot_mod, "ssh", lambda d: fake)
    e = raised(lambda: snapshot(SW9, vrfs=["v6only"]))
    hint = " Junos matched the name in other letters: the instance is 'V6ONLY'. To read it, write routes(d, vrf=\"V6ONLY\")."
    assert str(e) == (j2(None, "SW9", "v6only") + m34(None, "SW9", "v6only", "it holds the table 'V6ONLY.inet6.0'",
                                                      junos=True) + hint + RETURNED)
    assert "A name typed wrong" not in str(e) and fake.closed == 1
    assert sent() == [G, j("v6only"), j("v6only", six=True)]


@pytest.mark.parametrize("answer", [
    "% IP routing table vrf V6ONLY does not exist now\n",  # M03: words after the sentence
    "% IP routing table vrf v6only does not exist\n",  # M70: the name in other letters than asked
    "% IP ROUTING TABLE VRF V6ONLY DOES NOT EXIST\n",  # M77: the sentence in upper case
], ids=["trailing-words", "name-other-letters", "upper-case"])
def test_1f2_only_the_exact_sentence_sends_the_proof(folder: Path, answer: str) -> None:
    # R3: 1f-2 step 2 asks for the exact sentence with the name as asked; anything else is today's VrfError, no M34
    put(folder, "R1", "show ip route vrf V6ONLY", answer)
    put(folder, "R1", "show ipv6 route vrf V6ONLY", lab("R1", "show_ipv6_route_vrf_v6only.txt"))  # never read
    e = raised(lambda: routes(R1, vrf="V6ONLY"))
    assert str(e) == ios4(folder, "R1", "V6ONLY", answer.strip())
    assert "Nor does" not in str(e) and sent() == ["show ip route vrf V6ONLY"]


def test_1f2_the_sentence_with_spaces_around_sends_the_proof(folder: Path) -> None:
    # R3 (M109): the line is compared stripped, as V15 compares its line
    put(folder, "R1", "show ip route vrf V6ONLY", "   % IP routing table vrf V6ONLY does not exist   \n")
    put(folder, "R1", "show ipv6 route vrf V6ONLY", lab("R1", "show_ipv6_route_vrf_v6only.txt"))
    t = routes(R1, vrf="V6ONLY")
    assert len(t) == 4 and t.families == (4, 6) and len(t.ipv4) == 0
    assert sent() == ["show ip route vrf V6ONLY", "show ipv6 route vrf V6ONLY"]


def test_a_refused_ipv6_answer_with_the_header_does_not_prove(folder: Path) -> None:
    # R4 (M51): a refusal at the start of the IPv6 answer wins over a header naming the vrf (1f-16)
    put(folder, "R1", "show ip route vrf V6ONLY", lab("R1", "show_ip_route_vrf_v6only.txt"))
    put(folder, "R1", "show ipv6 route vrf V6ONLY", CARET + lab("R1", "show_ipv6_route_vrf_v6only.txt"))
    e = raised(lambda: routes(R1, vrf="V6ONLY"))
    assert str(e) == (ios4(folder, "R1", "V6ONLY", "% IP routing table vrf V6ONLY does not exist")
                      + m34(folder, "R1", "V6ONLY", "it said '% Invalid input detected at '^' marker'"))


def test_junos_one_table_name_twice_is_named_once(folder: Path) -> None:
    # R4 (M87): U13 names each table once (91.11 [C-names-dup]), so M34 says "the table", not "the tables"
    put(folder, "SW9", j("V6X"), lab("SW1", J2))
    put(folder, "SW9", j("V6X", six=True),
        '<rpc-reply><route-information><route-table><table-name>Y.inet6.0</table-name></route-table><route-table>'
        '<table-name>Y.inet6.0</table-name></route-table></route-information></rpc-reply>')
    e = raised(lambda: routes(SW9, vrf="V6X"))
    assert str(e) == j2(folder, "SW9", "V6X") + m34(folder, "SW9", "V6X", "it holds the table 'Y.inet6.0'", junos=True)


def test_nxos_given_the_ios_sentence_sends_no_proof(folder: Path) -> None:
    # R4 (M95): the proof is for ios and iosxe only; a snapshot passes the proofs dict on nxos too (D75)
    put(folder, "N9", "show ip route", text_of(HERE / "vrf_golden" / "answers" / "N1" / "show_ip_route.txt"))
    put(folder, "N9", "show ip route vrf NOSUCH", "% IP routing table vrf NOSUCH does not exist\n")
    put(folder, "N9", "show ipv6 route vrf NOSUCH", "% IPv6 routing table NOSUCH does not exist\n")
    e = raised(lambda: snapshot(N9, vrfs=["NOSUCH"]))
    assert "Nor does" not in str(e) and str(e).endswith(RETURNED)
    assert sent() == ["show ip route", "show ip route vrf NOSUCH"]
