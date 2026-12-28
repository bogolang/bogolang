"""Step 4c of part 4 (DESIGN.md 90.48, "Step 4c"): VRF on Junos, routing instances, and the two
message corrections on ios, iosxe and nxos. Saved answers of a lab switch only; nothing connects."""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import device, platforms
from bogolang import snapshot as snap
from bogolang.device import Device
from bogolang.net import IP
from bogolang.routes import routes, vrfs
from bogolang.snapshot import VrfError, snapshot

REAL = Path(__file__).parent / "junos_real"
VRF = REAL / "vrf"
SW = Device(name="lab-sw1", ip=IP("127.0.0.1"), platform="junos")
R1 = Device(name="R1", ip=IP("192.0.2.1"), platform="iosxe")
N1 = Device(name="N1", ip=IP("192.0.2.2"), platform="nxos")
GLOBAL = "show route active-path | display xml"
INSTANCES = "show route instance | display xml"


def table(name: str) -> str:
    return f"show route active-path table {name}.inet.0 | display xml"


def fixture(name: str) -> str:
    return (VRF / name).read_text(encoding="utf-8")


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("BOGO_REPLAY", str(tmp_path))
    monkeypatch.delenv("BOGO_SAVE_REPLAY", raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    return tmp_path


def put(folder: Path, d: Device, command: str, text: str) -> Path:
    (folder / d.name).mkdir(parents=True, exist_ok=True)
    path = folder / d.name / f"{device._slug(command)}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def rows(t: object) -> list[str]:
    return [str(r) for r in t]  # type: ignore[attr-defined]


def raised(f: object, *a: object, **k: object) -> VrfError:
    with pytest.raises(VrfError) as e:
        f(*a, **k)  # type: ignore[operator]
    return e.value


# --- the proof (DECISIONS 51 to 54, 56) -----------------------------------------------------------

def test_the_exact_table_is_read(saved: Path) -> None:
    put(saved, SW, table("BOGO-A"), fixture("table_BOGO-A.txt"))
    assert rows(routes(SW, vrf="BOGO-A")) == ["Direct 192.0.2.129/32 is directly connected, lo0.1",
                                              "Static 203.0.113.128/25 discards the traffic"]
    assert [(r.command, r.ok) for r in device._RECORD] == [(table("BOGO-A"), True)]


def test_only_the_exact_table_of_two(saved: Path) -> None:
    put(saved, SW, table("BOGO-B"), fixture("table_BOGO_two_tables.txt"))
    assert rows(routes(SW, vrf="BOGO-B")) == [
        "Local 192.0.2.137/32 rejects the traffic: the sender is told it cannot be reached"]


def test_a_table_with_hidden_routes_only_is_empty(saved: Path) -> None:
    put(saved, SW, table("__juniper_private2__"), fixture("table_juniper_private2.txt"))
    assert len(routes(SW, vrf="__juniper_private2__")) == 0


def test_other_letters_are_j1_with_the_hint(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = put(saved, SW, table("bogo-a"), fixture("table_bogo-a_other_case.txt"))
    j1 = ("lab-sw1 did not answer 'show route active-path table bogo-a.inet.0 | display xml' with the table of the "
          "routing instance 'bogo-a': the answer holds the table 'BOGO-A.inet.0' and no table 'bogo-a.inet.0'. A "
          "routing-instance name is case-sensitive in Bogolang. Junos matched the name in other letters: the "
          "instance is 'BOGO-A'. To read it, write routes(d, vrf=\"BOGO-A\").")
    e = raised(routes, SW, vrf="bogo-a")
    assert str(e) == j1 + f" Under --replay this answer is the saved file {path}." + snap._SHARED
    assert (e.device, e.vrf) == ("lab-sw1", "bogo-a") and isinstance(e, ValueError)
    assert [r.ok for r in device._RECORD] == [True]


def test_j1_names_every_table_once_and_no_hint(saved: Path) -> None:
    put(saved, SW, table("BLUE"), (REAL / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8"))
    assert "the answer holds the tables 'inet.0', 'inet6.0' and no table 'BLUE.inet.0'." in str(
        raised(routes, SW, vrf="BLUE"))
    put(saved, SW, table("BOGO-C"), fixture("table_BOGO-A.txt"))
    e = str(raised(routes, SW, vrf="BOGO-C"))
    assert "holds the table 'BOGO-A.inet.0' and no table 'BOGO-C.inet.0'." in e and "Junos matched" not in e


def test_an_empty_answer_is_j2(saved: Path) -> None:
    path = put(saved, SW, table("mgmt_junos"), fixture("table_mgmt_junos_empty.txt"))
    six = saved / SW.name / f"{device._slug('show route active-path table mgmt_junos.inet6.0 | display xml')}.txt"
    # changed 2026-12-15 (DESIGN.md 91.16, 1f-3, M38, M34): the new hint, and J2 now sends the IPv6 proof, whose
    # saved answer this folder does not hold
    assert str(raised(routes, SW, vrf="mgmt_junos")) == (
        "lab-sw1 answered 'show route active-path table mgmt_junos.inet.0 | display xml' with no table "
        "'mgmt_junos.inet.0' and no error: the routing instance 'mgmt_junos' may exist with no IPv4 table, or with "
        "one that holds no route now. vrfs(d) lists the routing instances that have an IPv4 or an IPv6 table. "
        f"Under --replay this answer is the saved file {path}. Nor does the answer to 'show route active-path table "
        "mgmt_junos.inet6.0 | display xml' hold the table 'mgmt_junos.inet6.0': there is no saved answer for it under "
        f"--replay (the file needed is {six}).")


def test_an_error_is_j3_and_also_a_runtime_error(saved: Path) -> None:
    put(saved, SW, table("NOPE-X"), fixture("table_NOPE-X_error.txt"))
    e = raised(routes, SW, vrf="NOPE-X")
    assert str(e).startswith(
        "lab-sw1 has no routing instance 'NOPE-X' with an IPv4 table, or did not answer 'show route active-path "
        "table NOPE-X.inet.0 | display xml' with its table: the answer is an error, not a table. It said: 'No "
        "routing tables matching specification'. vrfs(d) lists the routing instances that have an IPv4 or an IPv6 "
        "table. Under --replay")  # changed 2026-12-15 (DESIGN.md 91.16, M38)
    assert isinstance(e, ValueError) and isinstance(e, RuntimeError) and type(e).__name__ == "VrfError"
    assert VrfError.__bases__ == (ValueError, RuntimeError)
    assert [r.ok for r in device._RECORD] == [True]


@pytest.mark.parametrize("inside, said", [
    ("<route-table-error-str></route-table-error-str>", "It said nothing."),
    ("", "It said nothing."),
    ("<route-table-error-str> No such table.. </route-table-error-str>", "It said: 'No such table'."),
    ("<route-table-error-str>one.\ntwo.</route-table-error-str>", "It said: 'one.\ntwo'."),
])
def test_j3_words(saved: Path, inside: str, said: str) -> None:
    text = fixture("table_NOPE-X_error.txt")
    start, end = text.index("<route-table-error-str>"), text.index("</route-table-error-str>") + 24
    put(saved, SW, table("X"), text[:start] + inside + text[end:])
    assert f"its table: the answer is an error, not a table. {said} vrfs(d)" in str(raised(routes, SW, vrf="X"))


@pytest.mark.parametrize("name, answer, hint", [
    ("master", "table_master_error.txt", True), ("default", "table_NOPE-X_error.txt", True),
    ("global", "table_mgmt_junos_empty.txt", True), ("Master", "table_NOPE-X_error.txt", False),
    ("all", "table_NOPE-X_error.txt", False)])
def test_the_global_table_hint(saved: Path, name: str, answer: str, hint: bool) -> None:
    put(saved, SW, table(name), fixture(answer))
    e = str(raised(routes, SW, vrf=name))
    assert ("The global table is read with routes(d), with no vrf. Under --replay" in e) is hint
    assert [r.command for r in device._RECORD] == [table(name)]  # sent, not refused before


def test_the_hint_never_follows_j1(saved: Path) -> None:
    put(saved, SW, table("master"), fixture("table_BOGO-A.txt"))
    assert "The global table" not in str(raised(routes, SW, vrf="master"))


def test_the_order_of_the_checks_on_the_answer(saved: Path) -> None:
    error = "<route-table-error><route-table-error-str>No.</route-table-error-str></route-table-error>"
    a = fixture("table_BOGO-A.txt")
    put(saved, SW, table("BOGO-A"), a.replace("<route-information", error + "<route-information", 1))
    assert len(routes(SW, vrf="BOGO-A")) == 2  # a <route-information> decides, even beside an error
    put(saved, SW, table("E"), fixture("table_mgmt_junos_empty.txt").replace("</rpc-reply>", error + "</rpc-reply>"))
    assert "with no table 'E.inet.0' and no error" in str(raised(routes, SW, vrf="E"))  # J2, not J3


@pytest.mark.parametrize("name", ["", "   "])
def test_a_table_with_no_name_is_left_out(saved: Path, name: str) -> None:
    a = fixture("table_BOGO-A.txt").replace("<table-name>BOGO-A.inet.0</table-name>", f"<table-name>{name}</table-name>")
    put(saved, SW, table("BOGO-A"), a)
    assert "with no table 'BOGO-A.inet.0' and no error" in str(raised(routes, SW, vrf="BOGO-A"))
    beside = a.replace("<route-table>", "<route-table><table-name>inet.0</table-name></route-table><route-table>", 1)
    put(saved, SW, table("BOGO-A"), beside)
    assert "the answer holds the table 'inet.0' and no table" in str(raised(routes, SW, vrf="BOGO-A"))


def test_a_refusal_line_then_the_table_gives_the_table(saved: Path, capsys: pytest.CaptureFixture[str]) -> None:
    put(saved, SW, table("BOGO-A"), "error: something odd\n" + fixture("table_BOGO-A.txt"))
    assert len(routes(SW, vrf="BOGO-A")) == 2  # 0.2.0's reading kept (the ruling of 4c)
    assert "warning: lab-sw1 refused" in capsys.readouterr().err and not device._RECORD[0].ok


@pytest.mark.parametrize("answer, words", [
    ("""<rpc-reply><xnm:error xmlns:xnm="x"><message>bad name.</message></xnm:error></rpc-reply>""",
     "as asked: it said 'bad name.'."),
    ("<rpc-reply><lldp-neighbors-information/></rpc-reply>", "as asked: the answer has no <route-information>."),
    ("syntax error, expecting <command>.\n", "as asked: it said 'syntax error, expecting <command>.'."),
    ("<rpc-reply><route-information>", "as asked: the answer is not complete XML."),
])
def test_what_is_not_the_xml_asked_stays_a_runtime_error(saved: Path, answer: str, words: str) -> None:
    put(saved, SW, table("BLUE"), answer)
    with pytest.raises(RuntimeError) as e:
        routes(SW, vrf="BLUE")
    assert type(e.value) is RuntimeError and str(e.value).endswith(words)


def test_the_global_table_is_untouched(saved: Path) -> None:
    base = (REAL / "show_route_active_path_display_xml.txt").read_text(encoding="utf-8")
    put(saved, SW, GLOBAL, base)
    before = [(str(r), r.distance, r.metric) for r in routes(SW)]
    put(saved, SW, GLOBAL, fixture("global_with_instances.txt"))
    # 9: the 7 routes of inet.0 and, since DESIGN.md 91.10 1c-1 (2026-12-14), the 2 of inet6.0
    assert [(str(r), r.distance, r.metric) for r in routes(SW)] == before and len(before) == 9


# --- vrfs(d) (DECISIONS 55, 57, 59) ---------------------------------------------------------------

def test_vrfs_reads_junos(saved: Path) -> None:
    put(saved, SW, INSTANCES, fixture("instance.txt"))
    assert vrfs(SW) == ["BOGO-A", "BOGO-B"]
    assert [r.command for r in device._RECORD] == [INSTANCES]
    assert platforms.has("junos", "vrfs") and not hasattr(platforms, "_LATER")


def core(name: str, *ribs: str) -> str:
    return (f"<instance-core><instance-name>{name}</instance-name>"
            + "".join(f"<instance-rib><irib-name>{r}</irib-name></instance-rib>" for r in ribs) + "</instance-core>")


def test_vrfs_by_its_rule(saved: Path) -> None:
    body = "".join([core("master", "inet.0", "master.inet.0"), core("X", "X.inet6.0"), core("Y", "X.inet.0"), core("A", "A.inet.0"),
                    core("A", "A.inet.0"), core("A B", "A B.inet.0"), core("__p__", "__p__.inet.0"), core("", ".inet.0"),
                    core(" S ", " S.inet.0 "), core("N")])
    put(saved, SW, INSTANCES, f"<rpc-reply><instance-information>{body}</instance-information></rpc-reply>")
    assert vrfs(SW) == ["X", "A", "A B", "S"]  # changed 2026-12-15 (DESIGN.md 91.16 1f-1): X.inet6.0 lists X
    put(saved, SW, INSTANCES, f"<rpc-reply><instance-information>{core('master', 'inet.0')}</instance-information></rpc-reply>")
    assert vrfs(SW) == []


@pytest.mark.parametrize("answer", ["instance_BOGO_no_master.txt", "instance_NOPE-X_empty.txt"])
def test_vrfs_with_no_master_is_an_error(saved: Path, answer: str) -> None:
    put(saved, SW, INSTANCES, fixture(answer))
    with pytest.raises(ValueError) as e:
        vrfs(SW)
    assert str(e.value) == (
        "lab-sw1 did not answer 'show route instance | display xml' with its whole list of routing instances: the "
        "answer holds no instance 'master', which Junos always lists, so it may have been cut short. Read it again.")


@pytest.mark.parametrize("answer, why", [
    ("    ^\nsyntax error, expecting <command>.\n", None),
    ("error: permission denied\n" + "<rpc-reply><instance-information/></rpc-reply>", None),
    ("", "the answer is not complete XML"),
    ("<rpc-reply><instance-information><instance-core></rpc-reply>", r"the answer is not readable XML \(.+\)"),
    ("""<rpc-reply><xnm:error xmlns:xnm="x"><message>no..</message></xnm:error></rpc-reply>""", "it said 'no'"),
    ("<rpc-reply><route-information/></rpc-reply>", "the answer has no <instance-information>"),
])
def test_vrfs_refusals_and_odd_answers(saved: Path, answer: str, why: str | None) -> None:
    put(saved, SW, INSTANCES, answer)
    with pytest.raises(ValueError) as e:
        vrfs(SW)
    text = str(e.value)
    assert type(e.value) is ValueError and ".'." not in text
    if why is None:
        assert text.startswith("lab-sw1 refused 'show route instance | display xml': ")
        assert text.endswith(". Its vrfs could not be listed. On a device with no vrf, call snapshot(d) without vrfs.")
    else:
        import re
        assert re.fullmatch(r"lab-sw1 did not answer 'show route instance \| display xml' with its list of routing "
                            f"instances: {why}\\. On a device with no vrf, call snapshot\\(d\\) without vrfs\\.", text)


def test_the_platform_sentences_name_junos(saved: Path) -> None:
    fw = Device(name="FW1", ip=IP("192.0.2.9"), platform="asa")
    with pytest.raises(ValueError, match=r"^vrfs\(\) does not work on platform 'asa' \(FW1\)\. Supported platforms: "
                                         r"ios, iosxe, nxos, junos\.$"):
        vrfs(fw)


# --- snapshot(d, vrfs=[...]) (DECISIONS 58, 62, 64) -----------------------------------------------

def put_snapshot(folder: Path) -> None:
    put(folder, SW, GLOBAL, fixture("global_with_instances.txt"))
    put(folder, SW, table("BOGO-A"), fixture("table_BOGO-A.txt"))
    put(folder, SW, table("BOGO-B"), fixture("table_BOGO-B.txt"))
    put(folder, SW, table("mgmt_junos"), fixture("table_mgmt_junos_empty.txt"))
    for command, name in [("show lldp neighbors detail | display xml", "lab-sw1_show_lldp_neighbors_detail_display_xml"),
                          ("show interfaces terse | display xml", "show_interfaces_terse_display_xml"),
                          ("show configuration", "show_configuration")]:
        put(folder, SW, command, (REAL / f"{name}.txt").read_text(encoding="utf-8"))


def test_a_junos_snapshot_with_vrfs(saved: Path, tmp_path: Path) -> None:
    put_snapshot(saved)
    s = snapshot(SW, vrfs=("BOGO-A", "BOGO-B", "BOGO-A"))
    assert [r.command for r in device._RECORD] == [
        GLOBAL, table("BOGO-A"), table("BOGO-B"), "show lldp neighbors detail | display xml",
        "show interfaces terse | display xml", "show configuration"]
    assert s.vrfs == ["BOGO-A", "BOGO-B"] and repr(s).endswith(", 2 vrfs)")
    assert all(r["vrf"] == "BOGO-A" for r in s.vrf_routes["BOGO-A"]) and len(s.routes) == 7
    assert rows(routes(s, vrf="BOGO-A")) == ["Direct 192.0.2.129/32 is directly connected, lo0.1",
                                             "Static 203.0.113.128/25 discards the traffic"]
    s.save(str(tmp_path / "s.json"))
    assert snap.load_snapshot(str(tmp_path / "s.json")) == s and not snap.compare(s, s)


def test_a_junos_snapshot_without_vrfs_is_as_before(saved: Path) -> None:
    put_snapshot(saved)
    s = snapshot(SW)
    # changed 2026-12-14 (DESIGN.md 91.10 1f-6, X168): the two inet6.0 routes of the same answer follow the 7 IPv4 ones
    assert s.vrfs == [] and len(s.routes) == 9 and len(device._RECORD) == 4


def test_a_snapshot_stops_at_the_first_table_not_proved(saved: Path) -> None:
    put_snapshot(saved)
    e = str(raised(snapshot, SW, vrfs=["BOGO-A", "mgmt_junos", "BOGO-B"]))
    # changed 2026-12-15 (DESIGN.md 91.16, 1f-7, M34): J2 sends the IPv6 proof, whose saved answer is not in the folder
    six = device._slug("show route active-path table mgmt_junos.inet6.0 | display xml")
    assert e.endswith("Under --replay this answer is the saved file "
                      f"{saved / 'lab-sw1' / (device._slug(table('mgmt_junos')) + '.txt')}. Nor does the answer to "
                      "'show route active-path table mgmt_junos.inet6.0 | display xml' hold the table "
                      "'mgmt_junos.inet6.0': there is no saved answer for it under --replay (the file needed is "
                      f"{saved / 'lab-sw1' / (six + '.txt')}). snapshot() returned nothing.")
    assert [r.command for r in device._RECORD] == [GLOBAL, table("BOGO-A"), table("mgmt_junos")]


@pytest.mark.parametrize("names", [["master"], ["BOGO-A", "master"]])
def test_master_in_a_snapshot_is_refused_before_any_session(saved: Path, names: list[str]) -> None:
    with pytest.raises(ValueError) as e:
        snapshot(SW, vrfs=names)
    assert str(e.value) == ("snapshot: on junos the routing instance 'master' holds the global table, inet.0, which "
                            "every snapshot already holds. Leave it out of vrfs.") and not device._RECORD
    with pytest.raises(ValueError, match="is not a vrf name"):
        snapshot(SW, vrfs=["master", "A B"])


# --- the --save-replay warning on Junos (DECISION 61) ---------------------------------------------

def test_the_save_replay_warning_on_junos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("BOGO_REPLAY", raising=False)
    monkeypatch.setenv("BOGO_SAVE_REPLAY", str(tmp_path))
    monkeypatch.setattr(snap, "_SAVED", {})
    snap._saved(SW, table("BOGO-A"), "BOGO-A")
    snap._saved(SW, table("bogo-a"), "bogo-a")
    err = capsys.readouterr().err
    assert err.endswith("Under --replay the vrf 'BOGO-A' may then be refused.\n")
    snap._saved(R1, "show ip route vrf A", "A")
    snap._saved(R1, "show ip route vrf a", "a")
    assert capsys.readouterr().err.endswith("Under --replay the vrf 'A' will then be refused.\n")


# --- the two message corrections (DECISIONS 67, 68) -----------------------------------------------

@pytest.mark.parametrize("d, words", [(R1, "% Invalid input detected at '^' marker."),
                                      (N1, "% Invalid command at '^' marker.")])
@pytest.mark.parametrize("name", ["GREEN", "default", "all"])
def test_a_refused_vrf_command(saved: Path, d: Device, words: str, name: str) -> None:
    if d is N1 and name == "all":
        return  # refused before any session on nxos
    command = f"show ip route vrf {name}"
    path = put(saved, d, command, f"        ^\n{words}\n")
    assert str(raised(routes, d, vrf=name)) == (
        f"{d.name} refused '{command}': {words[:-1]}. The table of the vrf '{name}' could not be read. "
        f"Under --replay this answer is the saved file {path}.")
    assert not device._RECORD[0].ok


def test_a_refused_vrf_command_in_a_snapshot(saved: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(saved, R1, "show ip route", "Gateway of last resort is not set\n")
    put(saved, R1, "show ip route vrf GREEN", "        ^\n% Invalid input detected at '^' marker.\n")
    monkeypatch.delenv("BOGO_REPLAY")
    monkeypatch.setattr(snap, "ssh", lambda d: device.Session(d, device._Replay(saved, d)))
    assert str(raised(snapshot, R1, vrfs=["GREEN"])).endswith(
        "could not be read. snapshot() returned nothing.")


@pytest.mark.parametrize("line, quoted", [
    ("% No such thing.", "% No such thing"), ("% No such thing..", "% No such thing"), ("...", "..."),
    ("x" * 130 + ".", "x" * 120 + "..."), ("y" * 119 + "..", "y" * 119)])
def test_first_drops_the_trailing_full_stops(saved: Path, line: str, quoted: str) -> None:
    put(saved, R1, "show ip route vrf X", line + "\n")
    assert f"It said: '{quoted}'. vrfs(d)" in str(raised(routes, R1, vrf="X"))
