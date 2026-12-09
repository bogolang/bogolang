"""ASA banner lines in the configuration object (DESIGN.md 90.55).

The builder's own tests: the fixtures of 6.1 word for word and the cases T1 to T33 (with T7b and
T7c) of 6.2. On `asa` each `banner` line is one line; every other platform word reads banners as
before. The independent tests are tests/test_confobj_asa_banner_independent.py.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from bogolang import audit as audit_mod
from bogolang.acl import AclError, acl
from bogolang.audit import __bogo_add_rule__, __bogo_expect__, audit
from bogolang.confobj import load_config
from bogolang.device import Config, Device
from bogolang.net import IP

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

OTHERS = ("ios", "iosxe", "nxos")


def c(text: str, platform: str) -> Config:
    return Config(Device(name="t", ip=IP("192.0.2.254"), platform=platform), text, "")


def names(cfg: Config) -> list[str]:
    return [str(i.name) for i in cfg.interfaces]


@pytest.fixture
def p7(tmp_path: Path) -> str:
    p = tmp_path / "f7.cfg"
    p.write_text(F7_HOST, encoding="utf-8")
    return str(p)


# --- F1_END ----------------------------------------------------------------------------------------

def test_t1_banner_lines_found() -> None:
    assert c(F1_END, "asa").find("banner") == [
        "banner motd Authorised use only", "banner motd disconnect now if you are not authorised"]


def test_t2_access_group() -> None:
    assert c(F1_END, "asa").find("access-group") == ["access-group OUT-IN in interface outside"]


def test_t3_has_telnet() -> None:
    assert c(F1_END, "asa").has("telnet") is True


def test_t4_interfaces() -> None:
    assert names(c(F1_END, "asa")) == ["Gi0/0"]


def test_t5_acl() -> None:
    a = acl(c(F1_END, "asa"), "OUT-IN")
    assert repr(a) == "Acl(OUT-IN, asa-extended, 2 lines)"
    v = a.permits(IP("198.51.100.7"), IP("192.0.2.10"), port=443, protocol="tcp")
    assert v.permitted and v.number == 1


def test_t6_banner_sections() -> None:
    s = c(F1_END, "asa").section("banner motd")
    assert len(s) == 2 and [x.lines for x in s] == [[], []]


def test_t7_hostname() -> None:
    assert c(F1_END, "asa").hostname == "fw-a"


def test_t7b_load_config_name(p7: str) -> None:
    assert load_config(p7, platform="asa").device.name == "fw-h"


def test_t7c_config_hostname() -> None:
    assert c(F7_HOST, "asa").hostname == "fw-h"


# --- F2_FAR ----------------------------------------------------------------------------------------

def test_t8_objects() -> None:
    assert c(F2_FAR, "asa").find("object network") == [
        "object network SRV1", "object network SRV2", "object network SRV3", "object network KIOSK",
        "object network SRV4"]


def test_t9_object_srv3() -> None:
    v = acl(c(F2_FAR, "asa"), "IN").permits(IP("198.51.100.7"), IP("192.0.2.23"), port=22, protocol="tcp")
    assert v.permitted and v.number == 2


def test_t10_group() -> None:
    v = acl(c(F2_FAR, "asa"), "IN").permits(IP("198.51.100.7"), IP("192.0.2.22"), port=80, protocol="tcp")
    assert v.permitted and v.number == 3


def test_t11_kiosk_denied() -> None:
    v = acl(c(F2_FAR, "asa"), "IN").permits(IP("198.51.100.7"), IP("192.0.2.30"), port=443, protocol="tcp")
    assert not v.permitted and v.number == 5


def test_t12_kiosk_child() -> None:
    cfg = c(F2_FAR, "asa")
    assert cfg.find("host 192.0.2.30") == ["host 192.0.2.30"]
    assert cfg.section("object network KIOSK")[0].lines == ["host 192.0.2.30"]


# --- F3_BETWEEN ------------------------------------------------------------------------------------

def test_t13_access_group() -> None:
    assert c(F3_BETWEEN, "asa").find("access-group") == ["access-group IN in interface inside"]


def test_t14_interfaces() -> None:
    assert names(c(F3_BETWEEN, "asa")) == ["Gi0/1", "Gi0/2"]


def test_t15_dmz() -> None:
    a = acl(c(F3_BETWEEN, "asa"), "DMZ")
    assert repr(a) == "Acl(DMZ, asa-extended, 1 lines)"
    v = a.permits(IP("203.0.113.7"), IP("198.51.100.10"), port=443, protocol="tcp")
    assert v.permitted and v.number == 1


def test_t16_in_as_today() -> None:
    assert repr(acl(c(F3_BETWEEN, "asa"), "IN")) == "Acl(IN, asa-extended, 2 lines)"


# --- F4_GP -----------------------------------------------------------------------------------------

def test_t17_group_policy() -> None:
    assert c(F4_GP, "asa").section("group-policy GP1 attributes")[0].lines == [
        "banner value Welcome to the lab", "banner value use is logged", "vpn-tunnel-protocol ikev2",
        "dns-server value 192.0.2.53"]


def test_t18_has_ssh() -> None:
    assert c(F4_GP, "asa").has("ssh") is True


def test_t19_split_standard() -> None:
    a = acl(c(F4_GP, "asa"), "SPLIT")
    assert repr(a) == "Acl(SPLIT, asa-standard, 1 lines)"
    with pytest.raises(AclError, match="is a standard access list of an ASA"):
        a.permits(IP("198.51.100.7"), IP("192.0.2.10"))


# --- F5_FORMS --------------------------------------------------------------------------------------

def test_t20_forms() -> None:
    assert c(F5_FORMS, "asa").find("banner") == [
        "banner exec", "banner login -----------------", "banner asdm You are logged in to the manager",
        "banner motd x"]


def test_t21_no_banner() -> None:
    assert c(F5_FORMS, "asa").find("no banner") == ["no banner login"]


def test_t22_l1() -> None:
    v = acl(c(F5_FORMS, "asa"), "L1").permits(IP("203.0.113.7"), IP("192.0.2.40"))
    assert v.permitted and v.number == 1


# --- other platforms, the platform word, caches ----------------------------------------------------

@pytest.mark.parametrize("p", OTHERS)
def test_t23_ios_text_unchanged(p: str) -> None:
    cfg = c(I1_IOS, p)
    assert cfg.has("interface Loopback9") is False
    assert names(cfg) == ["Gi0/1"]
    assert cfg.section("banner motd")[0].lines == [
        "Authorised access only", "interface Loopback9", " ip address 198.51.100.9 255.255.255.255", "^C"]


def test_t24_ios_text_read_as_asa() -> None:
    cfg = c(I1_IOS, "asa")
    assert names(cfg) == ["Lo9", "Gi0/1"]
    assert cfg.find("^C") == ["^C"]
    assert cfg.section("banner motd")[0].lines == []


def test_t25_no_mix_in_one_process() -> None:
    assert [c(F1_END, p).has("telnet") for p in ("ios", "asa", "ios")] == [False, True, False]


def test_t26_nxos_unchanged() -> None:
    cfg = c(N1_NXOS, "nxos")
    assert (cfg.has("feature telnet"), cfg.has("feature ssh")) == (False, True)


@pytest.mark.parametrize("p", OTHERS)
def test_t27_asa_text_off_asa_as_today(p: str) -> None:
    assert c(F1_END, p).find("access-group") == []


def test_t28_alias(tmp_path: Path) -> None:
    f = tmp_path / "f1.cfg"
    f.write_text(F1_END, encoding="utf-8")
    assert load_config(str(f), platform="cisco_asa").find("access-group") == [
        "access-group OUT-IN in interface outside"]


def test_t29_bannerx() -> None:
    assert names(c("hostname r2\nbannerx ^C\ninterface Gi0/3\n", "ios")) == ["Gi0/3"]


def test_bannerx_with_three_words_is_not_banner() -> None:
    # T34, added by the code review: T29 has two words, so it cannot catch `banner` read as a prefix.
    for p in ("ios", "iosxe", "nxos", "asa"):
        assert names(c("hostname r2\nbannerx motd ^C\ninterface Gi0/3\n", p)) == ["Gi0/3"]


def test_no_banner_with_text_opens_nothing() -> None:
    # T35, added by the code review.
    for p in ("ios", "iosxe", "nxos", "asa"):
        assert names(c("hostname r\nno banner motd Keep out\ninterface Gi0/1\n", p)) == ["Gi0/1"]


def test_t30_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit_mod, "_RULES", [])
    folder = tmp_path / "cfgs"
    folder.mkdir()
    (folder / "f1.cfg").write_text(F1_END, encoding="utf-8")
    (folder / "f3.cfg").write_text(F3_BETWEEN, encoding="utf-8")

    def no_telnet(d: Device, config: Config, show: object) -> None:
        __bogo_expect__(not config.has("telnet "), 'not config.has("telnet ")')

    def group(d: Device, config: Config, show: object) -> None:
        __bogo_expect__(config.has("access-group "), 'config.has("access-group ")')

    __bogo_add_rule__(no_telnet, "no telnet", lambda d: d.name == "f1")
    __bogo_add_rule__(group, "access-group")
    devs = [Device(name=n, ip=IP("192.0.2.254"), platform="asa") for n in ("f1", "f3")]
    rows = audit(devs, configs=folder.as_posix(), parallel=1).rows
    assert [(r.device, r.rule, r.passed, r.detail) for r in rows] == [
        ("f1", "no telnet", False, 'not config.has("telnet ")'),
        ("f1", "access-group", True, ""),
        ("f3", "access-group", True, "")]


def test_t31_text_kept() -> None:
    cfg = c(F1_END, "asa")
    assert cfg.text == F1_END and cfg.lines == F1_END.splitlines()


def test_t32_indented_under_banner() -> None:
    cfg = c(F6_CHILD, "asa")
    assert cfg.section("banner motd")[0].lines == ["extra"]
    assert cfg.find("extra") == ["extra"]
    assert cfg.hostname == "h"


@pytest.mark.parametrize("word, platform, name", [
    ("ASA", "asa", "fw-h"), (" asa ", "asa", "fw-h"), ("cisco_asa", "asa", "fw-h"),
    ("netmiko:cisco_asa", "netmiko:cisco_asa", "f7")])
def test_t33_words(p7: str, word: str, platform: str, name: str) -> None:
    d = load_config(p7, platform=word).device
    assert (d.platform, d.name) == (platform, name)
