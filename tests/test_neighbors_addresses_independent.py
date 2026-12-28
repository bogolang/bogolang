"""Independent tests of step 1e of 0.4.0: neighbours with IPv6 management addresses, Neighbor.addresses and
Neighbor.ip, without the snapshot column (DESIGN.md 91.10 sections 2 G11, G13, G14, G15; 5; 10 item 15; 11 X145
to X155, X188, X189; 12).

Written from the contract only, by a worker who never read the code of step 1e. The builder may not edit this
file: a disagreement goes to the orchestrator with both readings. The readings taken where the contract can be
read two ways are listed in the notes of the test writer, kept outside the repository, and marked READING here.

Two kinds of test:
- STAYS (names start with test_stays_): what 0.3.0 did and step 1e must keep (5.3 "What stays as 0.3.0":
  neighbors() order, ports, names, sources; topology links; M25 words; every ip that 0.3.0 gave as an IPv4
  address, G15; every row's mgmt_address). They compare with tests/pair1_golden/today.json, captured once at
  10c2979 by tests/pair1_golden/capture.py, on every saved neighbour answer of the repository and every platform
  that reads its form. They pass today.
- NEW (every other test): the behaviour of 1e. They fail today, because the feature is missing.

Planted faults of 1e and the tests that catch them (section 12):
- PF69 (ip link-local, or IPv6 when an IPv4 one exists): test_X146_*, test_X145_lab_cdp_form.
- PF99 (addresses holding one address twice, or losing the Management address(es) block): test_X145_*,
  test_1e_1_each_address_once_by_IP_equality.
- PF100 (the merge computing ip from CDP only): test_X148_merge_link_local_cdp_global_lldp.
- PF104 (a 0.3.0 pickled Neighbor raising AttributeError): test_X153_pickled_neighbor.
- PF106 (an ip that 0.3.0 gave as an IPv4 address changed): test_X149_*, test_X150_*,
  test_stays_G15_neighbors_of_every_saved_answer.
- PF107 (Junos: ip taken from a later address when the first text does not read, or that text put in addresses,
  or a message written for it): test_X188_*.

Nothing is contacted: saved answers under BOGO_REPLAY, and the live transport replaced by a function that fails.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import json
import os
import pickle
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from bogolang import device
from bogolang.device import Device, Output, Row
from bogolang.net import IP, Intf
from bogolang.snapshot import snapshot
from bogolang.topology import Neighbor, neighbors, topology

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
GOLDEN = TESTS / "pair1_golden"
sys.path.insert(0, str(GOLDEN))

import p1_answers as A  # noqa: E402
from capture import JUNOS_FILES, made_cases, name_of, saved_neighbour_folders, slug  # noqa: E402

TODAY = json.loads((GOLDEN / "today.json").read_text(encoding="utf-8"))["neighbors"]

# Ruled on 2026-12-14 (READING 8, DESIGN.md 91.12 E9): the IOS and IOS-XE LLDP read passes over the line "Age: N
# seconds", so the lab LLDP answers, which 0.3.0 could not read, now read (12.2 item 15). The golden is never made
# again: the change is written here by hand. With CDP: each neighbour is merged, source cdp+lldp, and the line
# "could not be read" is gone. With CDP off ("X147 lab lldp"): the three LLDP entries of the answer, by local port,
# each with its System Name, its Port id, no platform, and the address of its last IP: line.
LAB_READ = ("ipv6_lab/R1 iosxe", "ipv6_lab/R1 ios", "ipv6_lab/R2 iosxe", "ipv6_lab/R2 ios", "made lab both")
for _k in LAB_READ:
    for _g in (TODAY[_k]["neighbors"], TODAY[_k].get("topology", {})):
        if "result" in _g and isinstance(_g["result"], list):
            _g["result"] = [x[:6] + ["cdp+lldp", x[7].replace(", cdp)", ", cdp+lldp)")] for x in _g["result"]]
        if "stderr" in _g:
            _g["stderr"] = "".join(x for x in _g["stderr"].splitlines(True) if "LLDP answer" not in x)
_N = "n-x147_lab_lldp"
TODAY["made X147 lab lldp"]["neighbors"].update(stderr="", result=[
    [_N, f"Eth0/{i}", "R2.lab.example", f"Et0/{i}", "", a, "lldp", f"Neighbor({_N} Eth0/{i} -> R2.lab.example Et0/{i}, lldp)"]
    for i, a in ((1, "192.0.2.2"), (2, "192.0.2.6"), (3, "198.51.100.2"))])


def no_live(*a: object, **k: object) -> None:
    raise AssertionError("the live transport was built: something was about to be contacted")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for k in ("BOGO_SAVE_REPLAY", "BOGO_DRY", "NTC_TEMPLATES_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOGO_NOW", "2026-12-14T09:00:00+01:00")
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(device, "_Live", no_live)
    return tmp_path


def record() -> list[list[Any]]:
    return [[e.device, e.command, e.ok, None if e.error is None else str(e.error)] for e in device.record()]


def unmask(value: Any, folder: Path) -> Any:
    if isinstance(value, str):  # the golden was captured on Windows: its path separators are made this system's
        return re.sub(r"<ANSWERS>([^ '\"]*)", lambda m: str(folder) + m[1].replace("\\", os.sep), value)
    if isinstance(value, list):
        return [unmask(v, folder) for v in value]
    return value


def unmask_all(value: Any, folder: Path) -> Any:
    if isinstance(value, dict):
        return {k: unmask_all(v, folder) for k, v in value.items()}
    if isinstance(value, list):
        return [unmask_all(v, folder) for v in value]
    return unmask(value, folder)


def shape(ns: list[Neighbor]) -> list[list[Any]]:
    return [[n.device, str(n.local_port), n.name, n.port, n.platform, None if n.ip is None else str(n.ip),
             n.source, repr(n)] for n in ns]


def put(root: Path, name: str, command: str, text: str) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    with open(root / name / f"{slug(command)}.txt", "w", encoding="utf-8", newline="") as f:
        f.write(text)


def made(env: Path, monkeypatch: pytest.MonkeyPatch, key: str, files: dict[str, str] | None = None) -> Device:
    """The device of a made-up case of the golden, its answers in a replay folder (files replaces them)."""
    platform, answers = made_cases()[key]
    root = env / "answers" / "made"
    for c, t in (files or answers).items():
        put(root, name_of(key), c, t)
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    return Device(name=name_of(key), ip=IP("192.0.2.201"), platform=platform)


def ips(*texts: str) -> tuple[IP, ...]:
    return tuple(IP(t) for t in texts)


def check(n: Neighbor, addresses: tuple[IP, ...], ip: str | None) -> None:
    """1e-1: addresses a tuple of IP, in order; 1e-2: ip."""
    assert type(n.addresses) is tuple  # D60
    assert all(isinstance(a, IP) for a in n.addresses)
    assert [str(a) for a in n.addresses] == [str(a) for a in addresses]
    assert n.addresses == addresses
    assert (None if n.ip is None else str(n.ip)) == ip


def ip_allowed(golden: str | None, n: Neighbor, platform: str) -> bool:
    """G15 and 1e-2: what ip may be, given what 0.3.0 gave."""
    if golden is not None and IP(golden).version == 4:
        return n.ip is not None and str(n.ip) == golden  # G15: never changes
    if platform == "nxos" and n.source == "lldp":
        return (None if n.ip is None else str(n.ip)) == golden  # rule 1
    if golden is None:  # only a global IPv6 address of addresses can fill it (rule 6, P12)
        return n.ip is None or (n.ip.version == 6 and n.ip in n.addresses
                                and not ipaddress.ip_address(str(n.ip)).is_link_local)
    return platform == "junos"  # 12.2 item 15: on Junos an IPv6 ip of 0.3.0 may change


# ==================================================================================================
# STAYS: every saved neighbour answer of the repository, on every platform that reads its form
# ==================================================================================================

SAVED = [(key, folder, p) for key, folder, plats in saved_neighbour_folders() for p in plats]


@pytest.mark.parametrize("key, folder, platform", SAVED, ids=[f"{k} {p}" for k, _, p in SAVED])
def test_stays_G15_neighbors_of_every_saved_answer(env: Path, monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str], key: str, folder: Path,
                                                    platform: str) -> None:
    # 5.3 "What stays": order, ports, names, sources, M25 words, every IPv4 ip (G15) [PF106]; repr unchanged
    # (READING 3). For tests/ipv6_lab, READING 8 as ruled: its LLDP answer now reads (LAB_READ).
    g = TODAY[f"{key} {platform}"]
    base = env / "answers"  # the folder layout of the capture, so that the paths in the words agree
    root = base / "saved" / slug(key) / platform
    shutil.copytree(folder, root / folder.name)
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    d = Device(name=folder.name, ip=IP("192.0.2.200"), platform=platform)
    gn = g["neighbors"]
    try:
        ns = neighbors(d)
    except Exception as e:  # noqa: BLE001
        assert unmask(gn.get("raises"), base) == [type(e).__name__, str(e)]
        return
    got = shape(ns)
    assert [x[:5] + x[6:] for x in got] == [x[:5] + x[6:] for x in unmask(gn["result"], base)]
    for n, x in zip(ns, gn["result"]):
        assert ip_allowed(x[5], n, platform), (x, n.ip)
    assert capsys.readouterr().err == unmask(gn["stderr"], base)
    t = topology([d], parallel=1)
    gt = unmask_all(g["topology"]["result"], base)
    assert [list(t.nodes), [[k.a, str(k.a_port), k.b, str(k.b_port)] for k in t.links], [list(f) for f in t.failed]] \
        == [gt["nodes"], gt["links"], gt["failed"]]


@pytest.mark.parametrize("name", ["lab-sw1", "lab-sw2"])
def test_stays_G15_junos_real(env: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    root = env / "j"
    put(root, name, A.JLLDP, A.read(TESTS / "junos_real" / f"{name}_show_lldp_neighbors_detail_display_xml.txt"))
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    ns = neighbors(Device(name=name, ip=IP("192.0.2.200"), platform="junos"))
    assert shape(ns) == TODAY[f"junos_real/{name} junos"]["neighbors"]["result"]


MADE = [k for k in made_cases()]


@pytest.mark.parametrize("key", MADE)
def test_stays_made_up_answers_order_names_ports_sources_and_IPv4_ip(env: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     capsys: pytest.CaptureFixture[str],
                                                                     key: str) -> None:
    # the made-up answers of this file, as 0.3.0 read them: same neighbours, same IPv4 ip (G15), same stderr
    d = made(env, monkeypatch, key)
    g = TODAY[f"made {key}"]["neighbors"]
    ns = neighbors(d)
    got = shape(ns)
    assert [x[:5] + x[6:] for x in got] == [x[:5] + x[6:] for x in g["result"]]
    for n, x in zip(ns, g["result"]):
        assert ip_allowed(x[5], n, d.platform), (x, n.ip)
    assert capsys.readouterr().err == unmask(g["stderr"], env / "answers")
    assert record() == unmask(g["record"], env / "answers")  # no new command (5.3 "Replay and record")


@pytest.mark.parametrize("key", [k for k in MADE if made_cases()[k][0] == "junos"])
def test_stays_D67_junos_row_mgmt_address(env: Path, monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    # 1e-5, D67, X152, X188: the row's mgmt_address stays 0.3.0's (here the first text, whatever its family)
    d = made(env, monkeypatch, key)
    for c, f in JUNOS_FILES.items():
        put(env / "answers" / "made", d.name, c, A.read(TESTS / "vrf_golden" / "answers" / "sw1" / f))
    rows = [{c: r[c] for c in r.columns} for r in snapshot(d).neighbors]
    want = TODAY[f"made {key}"]["snapshot rows"]["result"]
    assert [r["mgmt_address"] for r in rows] == [r["mgmt_address"] for r in want]


def test_stays_X154_read_in_part_with_an_ipv6_line_is_M25(env: Path, monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    # X154, 1e-4, G11: M25, no neighbour, as today
    d = made(env, monkeypatch, "X154 part")
    assert neighbors(d) == []
    err = capsys.readouterr().err
    assert err == TODAY["made X154 part"]["neighbors"]["stderr"]
    assert err.startswith(f"neighbors(): the CDP answer of {d.name} could not be read whole: ")


# ==================================================================================================
# NEW: the Neighbor class (X153, X155, D60, G13, 12.2 item 15)
# ==================================================================================================

def seven() -> Neighbor:
    return Neighbor("R1", Intf("Ethernet0/1"), "R2.lab.example", "Ethernet0/1", "Linux Unix", IP("192.0.2.2"), "cdp")


def test_X155_seven_positional_arguments() -> None:
    # X155: a 0.3.0 call works, addresses == (), len(dataclasses.fields(n)) == 8; addresses the last field (D60)
    n = seven()
    assert n.addresses == ()
    fields = dataclasses.fields(n)
    assert len(fields) == 8 and fields[-1].name == "addresses"
    assert [f.name for f in fields[:7]] == ["device", "local_port", "name", "port", "platform", "ip", "source"]
    assert len(dataclasses.astuple(n)) == 8 and dataclasses.asdict(n)["addresses"] == ()


def test_12_2_item15_equality_compares_addresses() -> None:
    a, b = seven(), seven()
    assert a == b
    b.addresses = (IP("192.0.2.2"),)
    assert a != b


def test_stays_repr_of_a_neighbour() -> None:
    # READING 3: the repr of 0.3.0 (its own __repr__) is kept; addresses do not appear in it
    n = seven()
    assert repr(n) == "Neighbor(R1 Eth0/1 -> R2.lab.example Ethernet0/1, cdp)"


def test_X153_pickled_neighbor() -> None:
    # X153 [PF104], G13: a Neighbor pickled with the class of 10c2979 and loaded: addresses == ()
    n = pickle.loads((GOLDEN / "neighbor_0_3_0.pickle").read_bytes())
    assert n.addresses == ()
    assert n == seven()
    assert str(n.ip) == "192.0.2.2" and n.source == "cdp"


# ==================================================================================================
# NEW: CDP on ios, iosxe (X145, X146)
# ==================================================================================================

def test_X145_lab_cdp_form(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X145 [PF99, PF69]: three entries; addresses IPv4, global, link-local, in order, each once (the management
    # block repeats the IPv4 line); ip the IPv4 address
    ns = neighbors(made(env, monkeypatch, "X145 lab cdp"))
    assert [str(n.local_port) for n in ns] == ["Eth0/1", "Eth0/2", "Eth0/3"]
    check(ns[0], ips("192.0.2.2", "2001:db8:0:a::2", "fe80::a8bb:ccff:fe00:210"), "192.0.2.2")
    check(ns[1], ips("192.0.2.6", "2001:db8:0:b::2", "fe80::2"), "192.0.2.6")
    check(ns[2], ips("198.51.100.2", "2001:db8:0:100::2", "fe80::a8bb:ccff:fe00:230"), "198.51.100.2")


def test_X145_lab_cdp_form_on_ios(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = made(env, monkeypatch, "X145 lab cdp")
    ns = neighbors(Device(name=d.name, ip=d.ip, platform="ios"))
    check(ns[0], ips("192.0.2.2", "2001:db8:0:a::2", "fe80::a8bb:ccff:fe00:210"), "192.0.2.2")


def test_X145_management_block_with_another_ipv4_address(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X145 [PF99]: addresses holds both, the entry's first; ip the entry's
    (n,) = neighbors(made(env, monkeypatch, "X145 mgmt other"))
    check(n, ips("192.0.2.2", "2001:db8:0:a::2", "fe80::a8bb:ccff:fe00:210", "192.0.2.99"), "192.0.2.2")


def test_X145_ipv4_only_in_management_block_ip_stays_None(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X145, 1e-2 rule 4, P9: addresses holds 192.0.2.98; ip None, as today (the entry block: link-local only)
    (n,) = neighbors(made(env, monkeypatch, "X145 mgmt only4"))
    check(n, ips("fe80::98", "192.0.2.98"), None)


def test_READING4_ipv4_only_in_management_block_and_a_global_ipv6(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # READING 4, ruled 2026-12-14 (DESIGN.md 91.12 E8): rule 4 keeps the management IPv4 address out of ip, and
    # an IPv6 address fills ip only when addresses holds no IPv4 address at all (rule 6 as corrected): None
    (n,) = neighbors(made(env, monkeypatch, "R4 mgmt only4 global6"))
    check(n, ips("2001:db8::97", "192.0.2.97"), None)


@pytest.mark.parametrize("key, addresses, ip", [
    ("X146 g6 ll", ("2001:db8::3", "fe80::3"), "2001:db8::3"),
    ("X146 ll only", ("fe80::3",), None),
    ("X146 ula", ("fe80::3", "fd00::1"), "fd00::1"),
    ("X146 mcast", ("ff02::1",), None),
    ("X146 loopback6", ("::1",), None),
], ids=["global-and-link-local", "link-local-only", "unique-local", "multicast-only", "loopback-only"])
def test_X146_ipv6_only_entries(env: Path, monkeypatch: pytest.MonkeyPatch, key: str, addresses: tuple[str, ...],
                                ip: str | None) -> None:
    # X146 [PF69], 1e-2 rule 6, D40: ip never link-local, multicast, loopback or unspecified; fc00::/7 counts
    (n,) = neighbors(made(env, monkeypatch, key))
    check(n, ips(*addresses), ip)


def test_X146_zone_is_cut_off(env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # X146, D68, G14: "IPv6 address: FE80::1%Vlan1  (link-local)" beside a global one: read whole, addresses holds
    # fe80::1 with no zone
    (n,) = neighbors(made(env, monkeypatch, "X146 zone"))
    check(n, ips("2001:db8::3", "fe80::1"), "2001:db8::3")
    assert "%" not in str(n.addresses[1])
    assert capsys.readouterr().err == ""


def test_1e_1_each_address_once_by_IP_equality(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1e-1 [PF99]: "each once (by IP equality)": 2001:DB8::3 and 2001:db8:0:0::3 are one address
    (n,) = neighbors(made(env, monkeypatch, "same twice"))
    check(n, ips("192.0.2.3", "2001:db8::3"), "192.0.2.3")


# ==================================================================================================
# NEW: LLDP on ios, iosxe (X147, X149) and the merge (X148)
# ==================================================================================================

def test_X147_lab_lldp_form_READING8(env: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    # X147: the lab LLDP form: addresses IPv4 then global; ip IPv4.
    # READING 8, ruled 2026-12-14 (DESIGN.md 91.12 E9): the IOS and IOS-XE LLDP read passes over "Age: N seconds",
    # so the case runs on the lab answer as it is saved [PF112]
    ns = neighbors(made(env, monkeypatch, "X147 lab lldp", {A.CDP: A.CDP_OFF, A.LLDP: A.LAB_LLDP_R1}))
    assert capsys.readouterr().err == ""
    assert [str(n.local_port) for n in ns] == ["Eth0/1", "Eth0/2", "Eth0/3"]
    check(ns[0], ips("192.0.2.2", "2001:db8:0:a::2"), "192.0.2.2")
    check(ns[1], ips("192.0.2.6", "2001:db8:0:b::2"), "192.0.2.6")
    check(ns[2], ips("198.51.100.2", "2001:db8:0:100::2"), "198.51.100.2")


# (an indented line, or one that starts with "Time", is read by the layout itself, as in 0.3.0: not tried here)
@pytest.mark.parametrize("line", ["Age: 327 minutes", "Age: 327", "Age: some seconds", "Age: 327 seconds ago",
                                  "Uptime: 327 seconds"],
                         ids=["minutes", "no-unit", "no-number", "a-word-after", "another-line"])
def test_X147_only_the_age_line_form_is_passed_over(env: Path, monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str], line: str) -> None:
    # READING 8 as ruled: only "Age:", a number, "seconds" is passed over; nothing else is loosened [PF112].
    # Each of these lines in place of "Age: 327 seconds" leaves the answer unread, as 0.3.0 left the lab answer.
    text = A.LAB_LLDP_R1.replace("Age: 327 seconds", line)
    assert text != A.LAB_LLDP_R1
    ns = neighbors(made(env, monkeypatch, "X147 lab lldp", {A.CDP: A.CDP_OFF, A.LLDP: text}))
    assert ns == []
    assert capsys.readouterr().err.endswith("could not be read. It gives no neighbours.\n")


def test_X147_ipv6_only(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (n,) = neighbors(made(env, monkeypatch, "X147 v6 only"))
    check(n, ips("2001:db8::4"), "2001:db8::4")


def test_X147_two_entries_each_with_its_own_addresses(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ns = neighbors(made(env, monkeypatch, "X147 two"))
    check(ns[0], ips("192.0.2.41", "2001:db8::41"), "192.0.2.41")
    check(ns[1], ips("192.0.2.51", "2001:db8::51"), "192.0.2.51")


def test_1e_1_oid_lines_are_not_addresses(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1e-1: "OID: and Other: lines are not addresses (T4)"
    (n,) = neighbors(made(env, monkeypatch, "lldp oid"))
    check(n, ips("192.0.2.40", "2001:db8::40"), "192.0.2.40")


def test_X149_two_IP_lines_ip_the_last(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X149 [PF106], 1e-2 rule 2, G15, P2: addresses both, in order; ip the last, the layout's, as 0.3.0
    (n,) = neighbors(made(env, monkeypatch, "X149 two ip"))
    check(n, ips("192.0.2.71", "192.0.2.72"), "192.0.2.72")
    assert TODAY["made X149 two ip"]["neighbors"]["result"][0][5] == "192.0.2.72"


def test_X148_merge_cdp_ipv4_lldp_ipv6(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X148: merged, addresses IPv4 then IPv6, ip IPv4, source cdp+lldp (1e-3)
    (n,) = neighbors(made(env, monkeypatch, "X148 merge"))
    check(n, ips("192.0.2.6", "2001:db8::6"), "192.0.2.6")
    assert n.source == "cdp+lldp"


def test_X148_merge_link_local_cdp_global_lldp(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1e-3 [PF100]: ip by 1e-2 on the merged entry: CDP has a link-local address only, LLDP a global one
    (n,) = neighbors(made(env, monkeypatch, "X148 merge ll"))
    check(n, ips("fe80::6", "2001:db8::6"), "2001:db8::6")
    assert n.source == "cdp+lldp"


def test_1e_3_lab_cdp_and_lldp_merged_READING8(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1e-3: the LLDP entry adds nothing CDP did not list (READING 8 as ruled: the lab LLDP answer as it is saved)
    ns = neighbors(made(env, monkeypatch, "lab both", {A.CDP: A.LAB_CDP_R1, A.LLDP: A.LAB_LLDP_R1}))
    assert [n.source for n in ns] == ["cdp+lldp"] * 3
    check(ns[0], ips("192.0.2.2", "2001:db8:0:a::2", "fe80::a8bb:ccff:fe00:210"), "192.0.2.2")
    check(ns[2], ips("198.51.100.2", "2001:db8:0:100::2", "fe80::a8bb:ccff:fe00:230"), "198.51.100.2")


# ==================================================================================================
# NEW: NX-OS (X150, X189) and AireOS (X151)
# ==================================================================================================

def test_X150_nxos_cdp_mgmt_block_first(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X150 [PF106], P2: addresses 2001:db8::7, 192.0.2.7, 198.51.100.7 in that order; ip 192.0.2.7, as 0.3.0
    (n,) = neighbors(made(env, monkeypatch, "X150"))
    check(n, ips("2001:db8::7", "192.0.2.7", "198.51.100.7"), "192.0.2.7")


def test_X150_nxos_cdp_no_ipv4_in_mgmt(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X150 as corrected by the ruling of 2026-12-14 (DESIGN.md 91.12 E8): rule 4 keeps the IPv4 address of
    # Interface address(es) out of ip (P12), and rule 6 gives nothing while addresses holds an IPv4 address: None
    (n,) = neighbors(made(env, monkeypatch, "X150 no4"))
    check(n, ips("2001:db8::7", "198.51.100.7"), None)


def test_X150_nxos_cdp_mgmt_block_empty(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X150, P12: ip None, as today; addresses still holds 198.51.100.7
    (n,) = neighbors(made(env, monkeypatch, "X150 empty"))
    check(n, ips("198.51.100.7"), None)


def test_X189_nxos_lldp_ipv4(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X189, 1e-1 (nxos LLDP), 1e-2 rule 1
    (n,) = neighbors(made(env, monkeypatch, "X189 v4"))
    check(n, ips("192.0.2.6"), "192.0.2.6")


def test_X189_nxos_lldp_ipv6_answer_as_0_3_0(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X189, rule 1: the answer "Management Address: 2001:db8::6": addresses (); ip 0.3.0's value (None at
    # 10c2979: the layout gives no address for it)
    (n,) = neighbors(made(env, monkeypatch, "X189 v6"))
    assert TODAY["made X189 v6"]["neighbors"]["result"][0][5] is None
    check(n, (), None)


def test_X189_nxos_lldp_made_up_ipv6_row_READING7(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # READING 7: X189's "made-up row whose value is 2001:db8::6" is a row the layout gives with that value
    # (the layout at 10c2979 gives no such row from an answer, see the test above); 0.3.0 set ip = IP(text).
    # The row is made by wrapping the layout's table() of the LLDP answer.
    real = Output.table

    def table(self: Output, *a: Any, **k: Any) -> Any:
        rows = real(self, *a, **k)
        if self.command == A.LLDP:
            return [Row({**{c: r[c] for c in r.columns}, "mgmt_address": "2001:db8::6"}) for r in rows]
        return rows

    monkeypatch.setattr(Output, "table", table)
    (n,) = neighbors(made(env, monkeypatch, "X189 v4"))
    check(n, (), "2001:db8::6")


def test_X151_aireos_cdp_link_local_after_ipv4(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X151 (91.2 X20 stands): both in addresses; ip the IPv4 one
    (n,) = neighbors(made(env, monkeypatch, "X151"))
    check(n, ips("192.0.2.1", "fe80::1"), "192.0.2.1")


# ==================================================================================================
# NEW: Junos (X152, X188, D62)
# ==================================================================================================

def test_X152_junos_ipv6_first_then_ipv4(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X152: addresses both, ip the IPv4 one (0.3.0 gave the IPv6 one, 12.2 item 15); rule 5
    (n,) = neighbors(made(env, monkeypatch, "X152"))
    assert TODAY["made X152"]["neighbors"]["result"][0][5] == "2001:db8::5"
    check(n, ips("2001:db8::5", "192.0.2.5"), "192.0.2.5")


def test_X152_junos_link_local_only(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # X152: ip None (it was that address)
    (n,) = neighbors(made(env, monkeypatch, "X152 ll"))
    check(n, ips("fe80::5"), None)


def test_1e_2_junos_ipv4_first(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (n,) = neighbors(made(env, monkeypatch, "junos v4 then v6"))
    check(n, ips("192.0.2.5", "2001:db8::5"), "192.0.2.5")


def test_D62_junos_family_by_text_not_type_word(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # D62, R-Q12: the type words say IPv4(1) for the IPv6 text and IPv6(2) for the IPv4 one
    (n,) = neighbors(made(env, monkeypatch, "junos wrong type"))
    check(n, ips("2001:db8::5", "192.0.2.5"), "192.0.2.5")


def test_X188_junos_first_text_not_an_address(env: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    # X188 [PF107], P5, G14: read, nothing on standard error; addresses == (IP("192.0.2.5"),); ip None, as today
    (n,) = neighbors(made(env, monkeypatch, "X188"))
    check(n, ips("192.0.2.5"), None)
    assert capsys.readouterr().err == ""


def test_junos_lab_answer_addresses(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = env / "j"
    put(root, "lab-sw1", A.JLLDP, A.read(TESTS / "junos_real" / "lab-sw1_show_lldp_neighbors_detail_display_xml.txt"))
    monkeypatch.setenv("BOGO_REPLAY", str(root))
    (n,) = neighbors(Device(name="lab-sw1", ip=IP("192.0.2.200"), platform="junos"))
    check(n, ips("192.0.2.15"), "192.0.2.15")
