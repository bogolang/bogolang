"""Independent tests of ASA banner lines in the configuration object (DESIGN.md 90.55).

Written from the contract (90.55) and the form of existing test files only. The writer never read
bogolang/confobj.py, device.py, acl.py nor any other source file. The builder never edits this
file: a disagreement goes to the orchestrator with both readings.

Parts:
- (a) the golden of today, tests/confobj_golden/banner_today.json (6.3, B-D9), made once from the
  code at 195dcbc by a script kept outside the repository. After the build every row is the same,
  but a row on `asa` of a text whose flag `opens` is True may move;
- (b) the hand-worked cases T1 to T33, T7b and T7c of 6.2, on the fixtures of 6.1;
- (c) "no other platform moves": each fixture read as ios, iosxe, nxos and with no platform gives
  what the golden holds;
- (d) the planted faults P1 to P13 of 6.4: the comment of each case names the faults it catches.

Text only: no device, no network, no subprocess.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

import pytest

from bogolang import audit as audit_mod
from bogolang import confobj, device
from bogolang.acl import AclError, acl
from bogolang.audit import __bogo_add_rule__, __bogo_expect__, audit
from bogolang.confobj import load_config
from bogolang.device import Config, Device
from bogolang.net import IP

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "confobj_golden" / "banner_today.json"
MADE_FROM = "195dcbc"
PLATFORMS = ["ios", "iosxe", "nxos", "asa", ""]  # "" is a text read with no platform word

# ============================================================== the fixtures of 6.1, typed from the contract

F1_END = """\
ASA Version 9.12(4)30
hostname fw-a
banner motd Authorised use only
banner motd disconnect now if you are not authorised
object network WEB1
 host 192.0.2.10
interface GigabitEthernet0/0
 nameif outside
 security-level 0
 ip address 203.0.113.2 255.255.255.0
telnet 192.0.2.0 255.255.255.0 inside
access-list OUT-IN extended permit tcp any object WEB1 eq https
access-list OUT-IN extended deny ip any any
access-group OUT-IN in interface outside
"""

F2_FAR = """\
ASA Version 9.12(4)30
hostname fw-b
banner motd Keep out
banner motd only staff may log in
object network SRV1
 host 192.0.2.21
object network SRV2
 host 192.0.2.22
object network SRV3
 host 192.0.2.23
object-group network SRVS
 network-object object SRV1
 network-object object SRV2
object network KIOSK
 host 192.0.2.30
object network SRV4
 host 192.0.2.24
access-list IN extended permit tcp any object SRV1 eq https
access-list IN extended permit tcp any object SRV3 eq ssh
access-list IN extended permit tcp any object-group SRVS eq www
access-list IN extended permit tcp any object SRV4 eq 8443
access-list IN extended deny ip any any
access-group IN in interface outside
"""

F3_BETWEEN = """\
ASA Version 9.12(4)30
hostname fw-c
interface GigabitEthernet0/1
 nameif inside
 security-level 100
 ip address 192.0.2.1 255.255.255.0
access-list IN extended permit tcp 192.0.2.0 255.255.255.0 any eq https
access-list IN extended deny ip any any
banner motd Zone of the lab
access-group IN in interface inside
interface GigabitEthernet0/2
 nameif dmz
 security-level 50
 ip address 198.51.100.1 255.255.255.0
access-list DMZ extended permit tcp any host 198.51.100.10 eq https
"""

F4_GP = """\
ASA Version 9.12(4)30
hostname fw-d
group-policy GP1 internal
group-policy GP1 attributes
 banner value Welcome to the lab
 banner value use is logged
 vpn-tunnel-protocol ikev2
 dns-server value 192.0.2.53
access-list SPLIT standard permit 192.0.2.0 255.255.255.0
ssh 192.0.2.0 255.255.255.0 inside
"""

F5_FORMS = """\
ASA Version 9.12(4)30
hostname fw-e
banner exec
no banner login
banner login -----------------
banner asdm You are logged in to the manager
banner motd x
object network H1
 host 192.0.2.40
access-list L1 extended permit ip any object H1
"""

F6_CHILD = """\
banner motd hi
  extra
hostname h
"""

F7_HOST = """\
ASA Version 9.12(4)30
banner motd Authorised use only
hostname fw-h
"""

I1_IOS = """\
hostname r1
banner motd ^C
Authorised access only
interface Loopback9
 ip address 198.51.100.9 255.255.255.255
^C
banner login #Lab router#
banner exec ^CLine one^C
interface GigabitEthernet0/1
 ip address 192.0.2.1 255.255.255.0
ip access-list extended IN
 permit tcp any host 192.0.2.10 eq 443
line vty 0 4
 transport input ssh
"""

N1_NXOS = """\
hostname sw1
banner motd #
Lab switch
feature telnet
#
feature ssh
interface Ethernet1/1
  ip address 192.0.2.5/24
ip access-list IN
  10 permit tcp any 192.0.2.10/32 eq 443
"""

FIXTURES = {"F1_END": F1_END, "F2_FAR": F2_FAR, "F3_BETWEEN": F3_BETWEEN, "F4_GP": F4_GP, "F5_FORMS": F5_FORMS,
            "F6_CHILD": F6_CHILD, "F7_HOST": F7_HOST, "I1_IOS": I1_IOS, "N1_NXOS": N1_NXOS}


def c(text: str, platform: str) -> Config:
    """The c(F, P) of 6.2."""
    return Config(Device(name="t", ip=IP("192.0.2.254"), platform=platform), text, "")


# ============================================================== the reading of one text (used by the golden too)

def _list_names(text: str) -> list[str]:
    """Every list name the text writes, in order, once: ASA and numbered IOS lines, named IOS and NX-OS lists."""
    names: list[str] = []
    for raw in text.splitlines():
        w = raw.split()
        if len(w) >= 2 and w[0] == "access-list":
            n = w[1]
        elif len(w) >= 3 and w[0] in ("ip", "ipv6") and w[1] == "access-list":
            n = w[3] if w[2] in ("extended", "standard") and len(w) >= 4 else w[2]
        else:
            continue
        if n not in names:
            names.append(n)
    return names


def _try(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except Exception as e:  # the outcome is the exact type and message
        return ["raised", type(e).__name__, str(e)]


def read_rows(text: str, platform: str) -> dict[str, Any]:
    """Every reader's outcome for one text under one platform word (6.3). JSON values only."""
    if platform == "":  # no platform word: the module functions with their default (5.1)
        return {
            "find": _try(lambda: confobj.find(text, "")),
            "banner": _try(lambda: [[s.line, list(s.lines)] for s in confobj.sections(text, "banner")]),
            "hostname": _try(lambda: confobj.hostname(text)),
            "interfaces": _try(lambda: [str(i.name) for i in confobj.interfaces(text)]),
        }
    made = _try(lambda: c(text, platform))
    if not isinstance(made, Config):
        return {"config": made}
    cf: Config = made
    rows: dict[str, Any] = {
        "find": _try(lambda: cf.find("")),
        "banner": _try(lambda: [[s.line, list(s.lines)] for s in cf.section("banner")]),
        "hostname": _try(lambda: cf.hostname),
        "interfaces": _try(lambda: [str(i.name) for i in cf.interfaces]),
    }
    for name in _list_names(text):
        rows["acl " + name] = _try(lambda: repr(acl(cf, name)))
        rows["permits " + name] = _try(lambda: str(acl(cf, name).permits(
            IP("192.0.2.10"), IP("198.51.100.10"), port=443, protocol="tcp")))
    return rows


def _dump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True)


def fold(rows: dict[str, Any]) -> dict[str, Any]:
    """The golden keeps a long value as the sha256 of its JSON text, to stay small; a short one as it is."""
    out: dict[str, Any] = {}
    for k, v in rows.items():
        d = _dump(v)
        out[k] = v if len(d) <= 120 else {"sha256": hashlib.sha256(d.encode("utf-8")).hexdigest()[:24], "len": len(d)}
    return out


# ============================================================== (a) the golden of today (6.3, B-D9)

def _golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _texts() -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in _golden()["texts"]}


def test_golden_shape() -> None:
    g = _golden()
    assert g["made_from"] == MADE_FROM
    assert b"\r" not in GOLDEN.read_bytes()
    ids = [t["id"] for t in g["texts"]]
    assert len(ids) == len(set(ids))
    for name in FIXTURES:  # the nine fixtures are in, as typed here
        t = _texts()["fixture:" + name]
        assert t["text"] == FIXTURES[name]
    # the two IOS texts with a delimited banner that the contract names (6.3) are in, and flagged
    assert _texts()["test_confobj.py:ROUTER"]["opens"] is True
    assert any(i.startswith("test_template.py:L52") and t["opens"] for i, t in _texts().items())
    for t in g["texts"]:
        assert sorted(t["rows"]) == sorted(PLATFORMS)


def test_golden_rows_stay_but_flagged_asa_rows() -> None:
    """Every row not flagged is identical; a row that moved is on `asa`, in a text with `opens` True."""
    bad = []
    for t in _golden()["texts"]:
        for p in PLATFORMS:
            now = fold(read_rows(t["text"], p))
            then = t["rows"][p]
            for key in sorted(set(now) | set(then)):
                if _dump(now.get(key)) == _dump(then.get(key)):
                    continue
                if p == "asa" and t["opens"]:
                    continue  # may move (6.3)
                bad.append((t["id"], p, key, then.get(key), now.get(key)))
    assert not bad, bad[:5]


# The contract (6.3, "Expected") says which `asa` rows move after the build: the nine fixtures and the
# two IOS texts with a delimited banner. Each must move (they fail today: nothing is built yet).
MOVERS = ["fixture:" + n for n in FIXTURES] + ["test_confobj.py:ROUTER", "test_template.py:L52"]


@pytest.mark.parametrize("tid", MOVERS)
def test_golden_asa_rows_that_move(tid: str) -> None:
    texts = _texts()
    if tid == "test_template.py:L52":
        tid = next(i for i in texts if i.startswith("test_template.py:L52"))
    t = texts[tid]
    assert t["opens"] is True
    now = fold(read_rows(t["text"], "asa"))
    moved = [k for k in set(now) | set(t["rows"]["asa"]) if _dump(now.get(k)) != _dump(t["rows"]["asa"].get(k))]
    assert moved, f"no `asa` row of {tid} moved"


# ============================================================== (c) no other platform moves (R2), generated

@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos", ""])
@pytest.mark.parametrize("name", list(FIXTURES))
def test_no_other_platform_moves(name: str, platform: str) -> None:
    # P1 (ios), P2 (every platform), P10 (keyed on the text) are caught here too.
    then = _texts()["fixture:" + name]["rows"][platform]
    assert _dump(fold(read_rows(FIXTURES[name], platform))) == _dump(then)


# ============================================================== (b) the hand-worked cases of 6.2

def verdict(v: Any) -> tuple[bool, int]:
    return bool(v.permitted), int(v.number)


def test_T1_find_banner() -> None:  # P3
    assert c(F1_END, "asa").find("banner") == [
        "banner motd Authorised use only", "banner motd disconnect now if you are not authorised"]


def test_T2_find_access_group() -> None:  # P3
    assert c(F1_END, "asa").find("access-group") == ["access-group OUT-IN in interface outside"]


def test_T3_has_telnet() -> None:  # P3
    assert c(F1_END, "asa").has("telnet") is True


def test_T4_interfaces() -> None:  # P4
    assert [str(i.name) for i in c(F1_END, "asa").interfaces] == ["Gi0/0"]


def test_T5_acl_out_in() -> None:
    a = acl(c(F1_END, "asa"), "OUT-IN")
    assert repr(a) == "Acl(OUT-IN, asa-extended, 2 lines)"
    assert verdict(a.permits(IP("198.51.100.7"), IP("192.0.2.10"), port=443, protocol="tcp")) == (True, 1)


def test_T6_one_section_per_banner_line() -> None:  # P13
    s = c(F1_END, "asa").section("banner motd")
    assert len(s) == 2 and [x.lines for x in s] == [[], []]


def test_T7_hostname() -> None:
    assert c(F1_END, "asa").hostname == "fw-a"


def test_T7b_load_config_name(tmp_path: Path) -> None:  # P9
    p7 = tmp_path / "f7.cfg"
    p7.write_text(F7_HOST, encoding="utf-8")
    assert load_config(str(p7), platform="asa").device.name == "fw-h"


def test_T7c_config_hostname() -> None:  # P11
    assert c(F7_HOST, "asa").hostname == "fw-h"


def test_T8_objects() -> None:
    assert c(F2_FAR, "asa").find("object network") == [
        "object network SRV1", "object network SRV2", "object network SRV3", "object network KIOSK",
        "object network SRV4"]


def test_T9_object_srv3() -> None:  # P5
    a = acl(c(F2_FAR, "asa"), "IN")
    assert verdict(a.permits(IP("198.51.100.7"), IP("192.0.2.23"), port=22, protocol="tcp")) == (True, 2)


def test_T10_group_srvs() -> None:  # P5
    a = acl(c(F2_FAR, "asa"), "IN")
    assert verdict(a.permits(IP("198.51.100.7"), IP("192.0.2.22"), port=80, protocol="tcp")) == (True, 3)


def test_T11_kiosk_denied() -> None:
    a = acl(c(F2_FAR, "asa"), "IN")
    assert verdict(a.permits(IP("198.51.100.7"), IP("192.0.2.30"), port=443, protocol="tcp")) == (False, 5)


def test_T12_kiosk_child() -> None:
    cf = c(F2_FAR, "asa")
    assert cf.find("host 192.0.2.30") == ["host 192.0.2.30"]
    assert cf.section("object network KIOSK")[0].lines == ["host 192.0.2.30"]


def test_T13_access_group_after_banner() -> None:
    assert c(F3_BETWEEN, "asa").find("access-group") == ["access-group IN in interface inside"]


def test_T14_interfaces_after_banner() -> None:  # P4
    assert [str(i.name) for i in c(F3_BETWEEN, "asa").interfaces] == ["Gi0/1", "Gi0/2"]


def test_T15_list_after_banner() -> None:
    a = acl(c(F3_BETWEEN, "asa"), "DMZ")
    assert repr(a) == "Acl(DMZ, asa-extended, 1 lines)"
    assert verdict(a.permits(IP("203.0.113.7"), IP("198.51.100.10"), port=443, protocol="tcp")) == (True, 1)


def test_T16_list_before_banner() -> None:  # unchanged
    assert repr(acl(c(F3_BETWEEN, "asa"), "IN")) == "Acl(IN, asa-extended, 2 lines)"


def test_T17_group_policy_lines() -> None:  # P8, P13
    assert c(F4_GP, "asa").section("group-policy GP1 attributes")[0].lines == [
        "banner value Welcome to the lab", "banner value use is logged", "vpn-tunnel-protocol ikev2",
        "dns-server value 192.0.2.53"]


def test_T18_ssh_after_group_policy() -> None:  # P8
    assert c(F4_GP, "asa").has("ssh") is True


def test_T19_standard_list_found() -> None:
    a = acl(c(F4_GP, "asa"), "SPLIT")
    assert repr(a) == "Acl(SPLIT, asa-standard, 1 lines)"
    with pytest.raises(AclError) as e:
        a.permits(IP("192.0.2.5"), IP("198.51.100.1"))  # the question is ours: 6.2 names none
    assert type(e.value) is AclError
    assert str(e.value).startswith("'SPLIT' is a standard access list of an ASA.")


def test_T20_banner_forms() -> None:
    assert c(F5_FORMS, "asa").find("banner") == [
        "banner exec", "banner login -----------------", "banner asdm You are logged in to the manager",
        "banner motd x"]


def test_T21_no_banner() -> None:
    assert c(F5_FORMS, "asa").find("no banner") == ["no banner login"]


def test_T22_list_after_asdm() -> None:
    a = acl(c(F5_FORMS, "asa"), "L1")
    assert verdict(a.permits(IP("203.0.113.7"), IP("192.0.2.40"))) == (True, 1)


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos"])
def test_T23_ios_banner_kept_off_asa(platform: str) -> None:  # P1, P2
    cf = c(I1_IOS, platform)
    assert cf.has("interface Loopback9") is False
    assert [str(i.name) for i in cf.interfaces] == ["Gi0/1"]
    assert cf.section("banner motd")[0].lines == [
        "Authorised access only", "interface Loopback9", " ip address 198.51.100.9 255.255.255.255", "^C"]


def test_T24_ios_text_read_as_asa() -> None:  # P10 (B-D3)
    cf = c(I1_IOS, "asa")
    assert [str(i.name) for i in cf.interfaces] == ["Lo9", "Gi0/1"]
    assert cf.find("^C") == ["^C"]
    assert cf.section("banner motd")[0].lines == []


def test_T25_no_mixing_in_one_process() -> None:  # P6
    assert [c(F1_END, "ios").has("telnet"), c(F1_END, "asa").has("telnet"), c(F1_END, "ios").has("telnet")] == [
        False, True, False]


def test_T26_nxos_banner() -> None:  # P2
    cf = c(N1_NXOS, "nxos")
    assert (cf.has("feature telnet"), cf.has("feature ssh")) == (False, True)


@pytest.mark.parametrize("platform", ["ios", "iosxe", "nxos"])
def test_T27_today_kept_off_asa(platform: str) -> None:  # P1, P2, P10
    assert c(F1_END, platform).find("access-group") == []


def test_T28_alias_reaches_asa(tmp_path: Path) -> None:
    p = tmp_path / "f1.cfg"
    p.write_text(F1_END, encoding="utf-8")
    assert load_config(str(p), platform="cisco_asa").find("access-group") == [
        "access-group OUT-IN in interface outside"]


def test_T29_bannerx_is_not_banner() -> None:  # P7
    assert [str(i.name) for i in c("hostname r2\nbannerx ^C\ninterface Gi0/3\n", "ios").interfaces] == ["Gi0/3"]


@pytest.fixture
def no_live(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("BOGO_REPLAY", "BOGO_DRY", "BOGO_SAVE_REPLAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(device, "_RECORD", [])
    monkeypatch.setattr(audit_mod, "_RULES", [])

    def refuse(*a: object, **k: object) -> None:
        raise AssertionError("a real connection was attempted")

    monkeypatch.setattr(device, "_Live", refuse)
    monkeypatch.setattr(device, "ssh", refuse)


def test_T30_audit(tmp_path: Path, no_live: None) -> None:  # P3
    folder = tmp_path / "cfgs"
    folder.mkdir()
    (folder / "FW1.cfg").write_text(F1_END, encoding="utf-8")
    (folder / "FW3.cfg").write_text(F3_BETWEEN, encoding="utf-8")

    def rule(name: str, test: Callable[[Any], bool], text: str, where: Any = None) -> None:
        def run(d: Device, config: Any, show: Any) -> None:
            __bogo_expect__(test(config), text)
        __bogo_add_rule__(run, name, where)

    rule("no-telnet", lambda cf: not cf.has("telnet "), 'not config.has("telnet ")', lambda d: d.name == "FW1")
    rule("group", lambda cf: cf.has("access-group "), 'config.has("access-group ")')
    devs = [Device(name=n, ip=IP(a), platform="asa") for n, a in (("FW1", "192.0.2.11"), ("FW3", "192.0.2.13"))]
    result = audit(devs, configs=folder.as_posix())
    got = {(r.device, r.rule): r.passed for r in result.rows}
    assert got == {("FW1", "no-telnet"): False, ("FW1", "group"): True, ("FW3", "group"): True}


def test_T31_text_kept() -> None:
    cf = c(F1_END, "asa")
    assert cf.text == F1_END and cf.lines == F1_END.splitlines()


def test_T32_indented_under_banner() -> None:  # P10, P11, P13
    cf = c(F6_CHILD, "asa")
    assert cf.section("banner motd")[0].lines == ["extra"]
    assert cf.find("extra") == ["extra"]
    assert cf.hostname == "h"


@pytest.mark.parametrize("word,platform,name", [
    ("ASA", "asa", "fw-h"), (" asa ", "asa", "fw-h"), ("cisco_asa", "asa", "fw-h"),
    ("netmiko:cisco_asa", "netmiko:cisco_asa", "f7")])
def test_T33_words(tmp_path: Path, word: str, platform: str, name: str) -> None:  # P12 (the netmiko row)
    p7 = tmp_path / "f7.cfg"
    p7.write_text(F7_HOST, encoding="utf-8")
    d = load_config(str(p7), platform=word).device
    assert (d.platform, d.name) == (platform, name)


# Planted faults (6.4) and the tests here that catch each:
# P1 rule on ios: T23, T27, test_no_other_platform_moves[ios], the golden test.
# P2 rule on every platform: T23, T26, T27, test_no_other_platform_moves, the golden test.
# P3 Config.find without the platform: T1, T2, T3, T30.
# P4 Config.interfaces without the platform: T4, T14.
# P5 acl._objects without the platform: T9, T10.
# P6 a cache on _parse keyed on the text only: T25.
# P7 _banner_end on words[0].startswith("banner"): T29 (and the golden test, on ios texts).
# P8 the rule at the top level only: T17, T18.
# P9 load_config does not pass its word to hostname: T7b, T33.
# P10 the rule keyed on the text: T24, T27, T32, test_no_other_platform_moves.
# P11 Config.hostname without the platform: T7c, T32.
# P12 the rule keyed on platform.endswith("asa"): T33 (netmiko row).
# P13 Config.section without the platform: T6, T17, T32.
