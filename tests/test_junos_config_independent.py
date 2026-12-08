"""Independent tests of the Junos configuration reader, written from the contract only.

They cover `bogolang.junos` (both forms, find, sections, set_lines, inactive, warnings),
the configuration object on Junos, `diff`, and the read-only rule of a Junos session.
"""
from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from bogolang import junos, platforms
from bogolang.confobj import load_config
from bogolang.device import Config, _check, _junos_command, diff

# --- The same configuration in both forms --------------------------------------------------------

BRACES = """\
## Last commit: 2026-01-01 10:00:00 UTC by admin
version 20.4R3.8;
groups {
    COMMON {
        system {
            ntp {
                server 192.0.2.123;
            }
        }
    }
}
apply-groups COMMON;
system {
    host-name edge1;
    domain-name example.net;
    /* login banner: braces { and ; are
       inside this annotation */
    login {
        message "Authorised use only; {no} #entry";
        user ops {
            uid 2001;
            class super-user;
            authentication {
                encrypted-password "$6$abc$def"; ## SECRET-DATA
            }
        }
    }
    services {
        ssh {
            root-login deny;
        }
        netconf {
            ssh;
        }
        inactive: telnet;
    }
    syslog {
        host 198.51.100.10 {
            any notice;
        }
        file messages {
            any notice;
            authorization info;
        }
    }
}
interfaces {
    ge-0/0/0 {
        description "to core1, port 1";
        unit 0 {
            family inet {
                address 192.0.2.1/30;
            }
        }
    }
    ge-0/0/1 {
        unit 0 {
            family ethernet-switching {
                interface-mode trunk;
                vlan {
                    members [ users voice ];
                }
            }
        }
    }
    ge-0/0/10 {
        disable;
        description "spare # not used";
    }
    inactive: ge-0/0/2 {
        unit 0 {
            family inet {
                address 203.0.113.1/24;
            }
        }
    }
    lo0 {
        unit 0 {
            family inet {
                address 10.255.0.1/32;
            }
        }
    }
}
protocols {
    ospf {
        area 0.0.0.0 {
            interface ge-0/0/0.0;
            interface lo0.0 {
                passive;
            }
        }
    }
    lldp {
        interface all;
    }
}
firewall {
    family inet {
        filter PROTECT-RE {
            term allow-ssh {
                from {
                    source-address {
                        10.0.0.0/8;
                    }
                    protocol tcp;
                    destination-port ssh;
                }
                then accept;
            }
            term deny-rest {
                then {
                    count denied;
                    discard;
                }
            }
        }
    }
}
vlans {
    users {
        vlan-id 10;
    }
    voice {
        vlan-id 20;
    }
}
"""

SET_BODY = """\
set version 20.4R3.8
set groups COMMON system ntp server 192.0.2.123
set apply-groups COMMON
set system host-name edge1
set system domain-name example.net
set system login message "Authorised use only; {no} #entry"
set system login user ops uid 2001
set system login user ops class super-user
set system login user ops authentication encrypted-password "$6$abc$def"
set system services ssh root-login deny
set system services netconf ssh
set system services telnet
set system syslog host 198.51.100.10 any notice
set system syslog file messages any notice
set system syslog file messages authorization info
set interfaces ge-0/0/0 description "to core1, port 1"
set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/30
set interfaces ge-0/0/1 unit 0 family ethernet-switching interface-mode trunk
set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members users
set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members voice
set interfaces ge-0/0/10 disable
set interfaces ge-0/0/10 description "spare # not used"
set interfaces ge-0/0/2 unit 0 family inet address 203.0.113.1/24
set interfaces lo0 unit 0 family inet address 10.255.0.1/32
set protocols ospf area 0.0.0.0 interface ge-0/0/0.0
set protocols ospf area 0.0.0.0 interface lo0.0 passive
set protocols lldp interface all
set firewall family inet filter PROTECT-RE term allow-ssh from source-address 10.0.0.0/8
set firewall family inet filter PROTECT-RE term allow-ssh from protocol tcp
set firewall family inet filter PROTECT-RE term allow-ssh from destination-port ssh
set firewall family inet filter PROTECT-RE term allow-ssh then accept
set firewall family inet filter PROTECT-RE term deny-rest then count denied
set firewall family inet filter PROTECT-RE term deny-rest then discard
set vlans users vlan-id 10
set vlans voice vlan-id 20
"""

SET = (
    "## Last changed: 2026-01-01 10:00:00 UTC\n"
    + SET_BODY
    + "deactivate system services telnet\n"
    + "deactivate interfaces ge-0/0/2\n"
)

OFF_PREFIXES = [("system", "services", "telnet"), ("interfaces", "ge-0/0/2")]


def _expected() -> list[tuple[tuple[str, ...], bool]]:
    out = []
    for line in SET_BODY.splitlines():
        path = tuple(shlex.split(line, posix=False)[1:])
        off = any(path[: len(p)] == p for p in OFF_PREFIXES)
        out.append((path, off))
    return out


EXPECTED = _expected()


def pairs(text: str) -> list[tuple[tuple[str, ...], bool]]:
    return [(tuple(s.path), s.off) for s in junos.parse(text)]


# --- parse: both forms ---------------------------------------------------------------------------

def test_expected_list_is_sane() -> None:
    assert len(EXPECTED) == 35
    assert sum(off for _, off in EXPECTED) == 2


@pytest.mark.parametrize("text", [BRACES, SET], ids=["braces", "set"])
def test_both_forms_parse_to_the_same_statements(text: str) -> None:
    assert pairs(text) == EXPECTED


def test_paths_are_tuples_of_str() -> None:
    [s] = junos.parse("system {\n    host-name edge1;\n}\n")
    assert s.path == ("system", "host-name", "edge1")
    assert s.off is False


def test_quoted_words_keep_quotes_and_are_one_word() -> None:
    paths = [p for p, _ in pairs(BRACES)]
    assert ("system", "login", "message", '"Authorised use only; {no} #entry"') in paths
    assert ("interfaces", "ge-0/0/0", "description", '"to core1, port 1"') in paths
    assert ("interfaces", "ge-0/0/10", "description", '"spare # not used"') in paths


def test_secret_data_comment_is_dropped() -> None:
    paths = [p for p, _ in pairs(BRACES)]
    assert ("system", "login", "user", "ops", "authentication", "encrypted-password", '"$6$abc$def"') in paths
    assert not any("SECRET-DATA" in w for p in paths for w in p)
    assert not any("#" == w[:1] for p in paths for w in p)


def test_members_list_gives_one_statement_per_member() -> None:
    text = "vlans {\n    v {\n        members [ a b c ];\n    }\n}\n"
    assert [p for p, _ in pairs(text)] == [
        ("vlans", "v", "members", "a"),
        ("vlans", "v", "members", "b"),
        ("vlans", "v", "members", "c"),
    ]


def test_empty_block_and_bare_leaf_are_statements() -> None:
    text = "system {\n    services {\n        ssh { }\n        netconf;\n    }\n}\n"
    assert [p for p, _ in pairs(text)] == [
        ("system", "services", "ssh"),
        ("system", "services", "netconf"),
    ]


def test_multi_word_headers() -> None:
    text = "firewall {\n    filter F1 {\n        term t1 {\n            then accept;\n        }\n    }\n}\n"
    assert [p for p, _ in pairs(text)] == [("firewall", "filter", "F1", "term", "t1", "then", "accept")]


def test_block_with_statements_is_not_itself_a_statement() -> None:
    paths = [p for p, _ in pairs(BRACES)]
    assert ("system",) not in paths
    assert ("system", "services") not in paths
    assert ("interfaces", "ge-0/0/0", "unit", "0") not in paths


@pytest.mark.parametrize(
    "inside",
    [
        '"a { b"',
        '"a } b"',
        '"a ; b"',
        '"a # b"',
        '"a /* b */ c"',
        '"[ a b ]"',
    ],
)
def test_special_characters_inside_quotes_are_plain(inside: str) -> None:
    text = f"system {{\n    login {{\n        message {inside};\n    }}\n    host-name edge1;\n}}\n"
    assert [p for p, _ in pairs(text)] == [
        ("system", "login", "message", inside),
        ("system", "host-name", "edge1"),
    ]


def test_backslash_escapes_a_quote_inside_quotes() -> None:
    text = 'interfaces {\n    ge-0/0/0 {\n        description "say \\"hi\\" ; {";\n    }\n    lo0 {\n        disable;\n    }\n}\n'
    stmts = junos.parse(text)
    assert len(stmts) == 2
    word = stmts[0].path[-1]
    assert stmts[0].path[:3] == ("interfaces", "ge-0/0/0", "description")
    assert len(stmts[0].path) == 4
    assert word.startswith('"say') and word.endswith('"')
    assert stmts[1].path == ("interfaces", "lo0", "disable")


def test_multi_line_annotation_is_dropped() -> None:
    text = "system {\n    /* first line\n       host-name fake;\n       second line */\n    host-name edge1;\n}\n"
    assert [p for p, _ in pairs(text)] == [("system", "host-name", "edge1")]


def test_hash_comment_only_when_it_starts_a_word() -> None:
    text = "system {\n    host-name edge1; # trailing note\n    domain-name a#b;\n}\n# a whole line\n"
    assert [p for p, _ in pairs(text)] == [
        ("system", "host-name", "edge1"),
        ("system", "domain-name", "a#b"),
    ]


def test_inactive_block_switches_off_everything_inside() -> None:
    off = {p: o for p, o in pairs(BRACES)}
    assert off[("interfaces", "ge-0/0/2", "unit", "0", "family", "inet", "address", "203.0.113.1/24")] is True
    assert off[("system", "services", "telnet")] is True
    assert off[("system", "services", "ssh", "root-login", "deny")] is False


def test_nested_inactive() -> None:
    text = "inactive: interfaces {\n    inactive: ge-0/0/3 {\n        disable;\n    }\n    ge-0/0/4 {\n        disable;\n    }\n}\n"
    assert pairs(text) == [
        (("interfaces", "ge-0/0/3", "disable"), True),
        (("interfaces", "ge-0/0/4", "disable"), True),
    ]
    assert sorted(junos.inactive(text)) == ["interfaces", "interfaces ge-0/0/3"]


def test_inactive_on_multi_word_header() -> None:
    text = "firewall {\n    filter F1 {\n        inactive: term t1 {\n            then accept;\n        }\n        term t2 {\n            then discard;\n        }\n    }\n}\n"
    assert pairs(text) == [
        (("firewall", "filter", "F1", "term", "t1", "then", "accept"), True),
        (("firewall", "filter", "F1", "term", "t2", "then", "discard"), False),
    ]
    assert junos.inactive(text) == ["firewall filter F1 term t1"]


def test_protect_changes_nothing() -> None:
    text = "protect: system {\n    host-name edge1;\n    protect: services {\n        ssh;\n    }\n}\n"
    assert pairs(text) == [
        (("system", "host-name", "edge1"), False),
        (("system", "services", "ssh"), False),
    ]
    assert junos.inactive(text) == []


@pytest.mark.parametrize(
    "line, word",
    [
        ("description inactive:old;", "inactive:old"),
        ('description "inactive: old";', '"inactive: old"'),
    ],
)
def test_inactive_deeper_in_a_line_is_a_plain_word(line: str, word: str) -> None:
    text = f"interfaces {{\n    ge-0/0/5 {{\n        {line}\n    }}\n}}\n"
    assert pairs(text) == [(("interfaces", "ge-0/0/5", "description", word), False)]
    assert junos.inactive(text) == []


def test_tabs_and_windows_line_ends() -> None:
    text = BRACES.replace("    ", "\t").replace("\n", "\r\n")
    assert pairs(text) == EXPECTED
    assert pairs(SET.replace("\n", "\r\n")) == EXPECTED


def test_everything_on_few_lines() -> None:
    text = "system { host-name edge1; services { ssh; } }\n"
    assert [p for p, _ in pairs(text)] == [("system", "host-name", "edge1"), ("system", "services", "ssh")]


@pytest.mark.parametrize("text", ["", "\n\n", "   \n", "## only a comment\n", "/* a\n b */\n# c\n", "\r\n"])
def test_empty_or_comment_only_text(text: str) -> None:
    assert junos.parse(text) == []
    assert junos.set_lines(text) == []
    assert junos.hostname(text) == ""
    assert junos.inactive(text) == []
    assert junos.warnings(text) == []


def test_deep_nesting() -> None:
    depth = 40
    opening = "".join(f"{'    ' * i}a{i} {{\n" for i in range(depth))
    closing = "".join(f"{'    ' * i}}}\n" for i in reversed(range(depth)))
    text = opening + "    " * depth + "leaf;\n" + closing
    [s] = junos.parse(text)
    assert s.path == tuple(f"a{i}" for i in range(depth)) + ("leaf",)


# --- parse: errors (braces) ----------------------------------------------------------------------

@pytest.mark.parametrize(
    "text, line",
    [
        ("system {\n    host-name edge1\n}\n", 2),
        ("system {\n    host-name edge1;\n}\n}\n", 4),
        ('system {\n    host-name edge1;\n    login {\n        message "open;\n    }\n}\n', 4),
        ("vlans {\n    v {\n        members [ a b ] c;\n    }\n}\n", 3),
        ("x {\n    members [ a b ] {\n        y;\n    }\n}\n", 2),
        ("foo bar\n", 1),
        ("## Last commit: x\nsystem {\n    host-name edge1;\n}\nversion 1\n", 5),
    ],
    ids=["no-semicolon", "extra-close", "open-quote", "words-after-list", "list-then-brace", "bare-words", "late"],
)
def test_braces_errors_name_the_line(text: str, line: int) -> None:
    with pytest.raises(ValueError, match=rf"\bline {line}\b"):
        junos.parse(text)


def test_block_never_closed_raises() -> None:
    with pytest.raises(ValueError, match=r"\bline \d+"):
        junos.parse("system {\n    host-name edge1;\n    services {\n        ssh;\n    }\n")


def test_error_in_crlf_text_names_the_right_line() -> None:
    with pytest.raises(ValueError, match=r"\bline 3\b"):
        junos.parse("system {\r\n    host-name edge1;\r\n    domain-name x\r\n}\r\n")


# --- parse: set form -----------------------------------------------------------------------------

def test_set_form_detected_after_comments_and_blank_lines() -> None:
    text = "\n## header\n\nset system host-name edge1\n# note\nset system services ssh\n"
    assert pairs(text) == [(("system", "host-name", "edge1"), False), (("system", "services", "ssh"), False)]


def test_set_form_quoted_value() -> None:
    assert pairs('set system login message "a { b ; c # d"\n') == [
        (("system", "login", "message", '"a { b ; c # d"'), False)
    ]


def test_deactivate_switches_off_every_statement_under_the_path() -> None:
    text = (
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.5/30\n"
        "set interfaces ge-0/0/1 description uplink\n"
        "set interfaces ge-0/0/10 disable\n"
        "deactivate interfaces ge-0/0/1\n"
    )
    assert pairs(text) == [
        (("interfaces", "ge-0/0/1", "unit", "0", "family", "inet", "address", "192.0.2.5/30"), True),
        (("interfaces", "ge-0/0/1", "description", "uplink"), True),
        (("interfaces", "ge-0/0/10", "disable"), False),
    ]
    assert junos.inactive(text) == ["interfaces ge-0/0/1"]


def test_protect_line_changes_nothing() -> None:
    text = "set system host-name edge1\nprotect system\n"
    assert pairs(text) == [(("system", "host-name", "edge1"), False)]


@pytest.mark.parametrize(
    "bad",
    [
        "delete system services telnet",
        "edit system",
        "foo bar",
        "deactivate system services telnet",
        "deactivate system serv",
        "deactivate system host-name edge",
    ],
)
def test_set_form_errors_name_the_line(bad: str) -> None:
    text = "set system host-name edge1\nset system services ssh\n" + bad + "\n"
    with pytest.raises(ValueError, match=r"\bline 3\b"):
        junos.parse(text)


# --- find ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [BRACES, SET], ids=["braces", "set"])
@pytest.mark.parametrize(
    "start, found",
    [
        ("host-name", ["system host-name edge1"]),
        ("system host-name", ["system host-name edge1"]),
        ("system services", ["system services ssh root-login deny", "system services netconf ssh"]),
        ("services ssh", ["system services ssh root-login deny"]),
        ("telnet", []),
        ("system serv", []),
        ("ge-0/0/2", []),
        ("203.0.113.1/24", []),
        ("ntp", []),
        ("server 192.0.2.123", []),
        ("ge-0/0/1", [
            "interfaces ge-0/0/1 unit 0 family ethernet-switching interface-mode trunk",
            "interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members users",
            "interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members voice",
        ]),
        ("ge-0/0/0", [
            'interfaces ge-0/0/0 description "to core1, port 1"',
            "interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/30",
        ]),
        ("interface", [
            "protocols ospf area 0.0.0.0 interface ge-0/0/0.0",
            "protocols ospf area 0.0.0.0 interface lo0.0 passive",
            "protocols lldp interface all",
        ]),
        ("members voice", ["interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members voice"]),
        ("family inet address", [
            "interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/30",
            "interfaces lo0 unit 0 family inet address 10.255.0.1/32",
        ]),
        ("then", [
            "firewall family inet filter PROTECT-RE term allow-ssh then accept",
            "firewall family inet filter PROTECT-RE term deny-rest then count denied",
            "firewall family inet filter PROTECT-RE term deny-rest then discard",
        ]),
        ('description "to core1, port 1"', ['interfaces ge-0/0/0 description "to core1, port 1"']),
        ('"spare # not used"', ['interfaces ge-0/0/10 description "spare # not used"']),
        ("groups COMMON", ["groups COMMON system ntp server 192.0.2.123"]),
        ("groups", ["groups COMMON system ntp server 192.0.2.123"]),
        ("apply-groups", ["apply-groups COMMON"]),
        ("inactive:", []),
        ("SECRET-DATA", []),
        ("Last", []),
        ("Host-name", []),
        ("vlans voice", ["vlans voice vlan-id 20"]),
        ("vlan-id 2", []),
        ("system host-name edge1 extra", []),
    ],
)
def test_find(text: str, start: str, found: list[str]) -> None:
    assert junos.find(text, start) == found


@pytest.mark.parametrize("start", ["", "   "])
def test_find_empty_start_raises(start: str) -> None:
    with pytest.raises(ValueError):
        junos.find(BRACES, start)


def test_find_extra_spaces_in_start() -> None:
    assert junos.find(BRACES, "  system   host-name ") == ["system host-name edge1"]


def test_find_groups_still_leaves_out_switched_off() -> None:
    text = "groups {\n    G {\n        system {\n            host-name g1;\n            inactive: domain-name x;\n        }\n    }\n}\n"
    assert junos.find(text, "groups") == ["groups G system host-name g1"]
    assert junos.find(text, "host-name") == []


def test_word_groups_not_first_level_is_not_special() -> None:
    text = "policy-options {\n    groups {\n        x;\n    }\n}\n"
    assert junos.find(text, "x") == ["policy-options groups x"]


# --- sections ------------------------------------------------------------------------------------

def secs(text: str, start: str) -> list[tuple[str, list[str]]]:
    return [(s.line, list(s.lines)) for s in junos.sections(text, start)]


@pytest.mark.parametrize("text", [BRACES, SET], ids=["braces", "set"])
def test_sections(text: str) -> None:
    assert secs(text, "interfaces ge-0/0/0") == [
        ("interfaces ge-0/0/0", ['description "to core1, port 1"', "unit 0 family inet address 192.0.2.1/30"])
    ]
    assert secs(text, "ge-0/0/0") == secs(text, "interfaces ge-0/0/0")
    assert secs(text, "system services") == [("system services", ["ssh root-login deny", "netconf ssh"])]
    assert secs(text, "filter PROTECT-RE") == [
        ("firewall family inet filter PROTECT-RE", [
            "term allow-ssh from source-address 10.0.0.0/8",
            "term allow-ssh from protocol tcp",
            "term allow-ssh from destination-port ssh",
            "term allow-ssh then accept",
            "term deny-rest then count denied",
            "term deny-rest then discard",
        ])
    ]
    assert secs(text, "vlan-id") == [("vlans users vlan-id", ["10"]), ("vlans voice vlan-id", ["20"])]
    assert secs(text, "system host-name edge1") == [("system host-name edge1", [])]
    assert secs(text, "ge-0/0/2") == []
    assert secs(text, "ntp") == []
    assert secs(text, "groups COMMON") == [("groups COMMON", ["system ntp server 192.0.2.123"])]
    assert secs(text, "unit 0") == [
        ("interfaces ge-0/0/0 unit 0", ["family inet address 192.0.2.1/30"]),
        ("interfaces ge-0/0/1 unit 0", [
            "family ethernet-switching interface-mode trunk",
            "family ethernet-switching vlan members users",
            "family ethernet-switching vlan members voice",
        ]),
        ("interfaces lo0 unit 0", ["family inet address 10.255.0.1/32"]),
    ]


def test_sections_excludes_inactive_lines_inside() -> None:
    [s] = junos.sections(BRACES, "system services")
    assert "telnet" not in s.lines


def test_section_methods_work_inside_the_block() -> None:
    [s] = junos.sections(BRACES, "system")
    assert s.line == "system"
    assert s.has("services ssh")
    assert s.has("host-name")
    assert not s.has("services telnet")
    assert not s.has("serv")
    found = s.find("root-login")
    assert len(found) == 1 and found[0].endswith("services ssh root-login deny")
    [user] = s.section("login user ops")
    assert user.line.endswith("login user ops")
    assert user.lines == ["uid 2001", "class super-user", 'authentication encrypted-password "$6$abc$def"']


def test_sections_empty_start_raises() -> None:
    with pytest.raises(ValueError):
        junos.sections(BRACES, "")


# --- hostname, inactive, warnings ----------------------------------------------------------------

@pytest.mark.parametrize(
    "text, name",
    [
        (BRACES, "edge1"),
        (SET, "edge1"),
        ("interfaces {\n    lo0 {\n        disable;\n    }\n}\n", ""),
        ("groups {\n    G {\n        system {\n            host-name g1;\n        }\n    }\n}\n", ""),
        ("system {\n    inactive: host-name edge1;\n}\n", ""),
        ("set system host-name edge1\ndeactivate system host-name\n", ""),
        ("set system host-name core1\n", "core1"),
    ],
)
def test_hostname(text: str, name: str) -> None:
    assert junos.hostname(text) == name


@pytest.mark.parametrize("text", [BRACES, SET], ids=["braces", "set"])
def test_inactive_lists_the_marks(text: str) -> None:
    assert junos.inactive(text) == ["system services telnet", "interfaces ge-0/0/2"]


def _has_group_warning(text: str) -> bool:
    w = junos.warnings(text)
    if not w:
        return False
    assert len(w) == 1
    assert "apply-groups" in w[0] and "not counted" in w[0]
    return True


@pytest.mark.parametrize(
    "text, expected",
    [
        (BRACES, True),
        (SET, True),
        ("system {\n    host-name edge1;\n}\n", False),
        ("interfaces {\n    ge-0/0/0 {\n        apply-groups G;\n        disable;\n    }\n}\n", True),
        ("system {\n    inactive: apply-groups G;\n    host-name edge1;\n}\n", False),
        ("inactive: interfaces {\n    apply-groups G;\n    ge-0/0/0 {\n        disable;\n    }\n}\n", False),
        ("groups {\n    G {\n        interfaces {\n            apply-groups H;\n        }\n    }\n}\n", False),
        ("set apply-groups G\ndeactivate apply-groups\n", False),
        ('system {\n    login {\n        message "apply-groups";\n    }\n}\n', False),
    ],
)
def test_warnings(text: str, expected: bool) -> None:
    assert _has_group_warning(text) is expected


# --- set_lines and the round trip ----------------------------------------------------------------

def test_set_lines_of_braces() -> None:
    body = ["set " + " ".join(p) for p, _ in EXPECTED]
    want: list[str] = []
    for line in body:
        want.append(line)
        if line == "set system services telnet":
            want.append("deactivate system services telnet")
        if line == "set interfaces ge-0/0/2 unit 0 family inet address 203.0.113.1/24":
            want.append("deactivate interfaces ge-0/0/2")
    assert junos.set_lines(BRACES) == want


def test_set_lines_of_set_form_keeps_every_statement() -> None:
    lines = junos.set_lines(SET)
    assert [x for x in lines if x.startswith("set ")] == SET_BODY.splitlines()
    assert sorted(x for x in lines if x.startswith("deactivate ")) == [
        "deactivate interfaces ge-0/0/2",
        "deactivate system services telnet",
    ]


ROUND_TRIP = [
    BRACES,
    SET,
    "inactive: interfaces {\n    inactive: ge-0/0/3 {\n        disable;\n    }\n    ge-0/0/4 {\n        disable;\n    }\n}\n",
    "system {\n    services {\n        ssh { }\n        inactive: telnet { }\n    }\n}\n",
    "firewall {\n    filter F1 {\n        inactive: term t1 {\n            then accept;\n        }\n        term t2 {\n            then discard;\n        }\n    }\n}\n",
    "vlans {\n    v {\n        members [ a b c ];\n    }\n}\n",
    'system {\n    login {\n        message "x { ; # y";\n    }\n}\n',
    "",
]


@pytest.mark.parametrize("text", ROUND_TRIP)
def test_round_trip(text: str) -> None:
    again = "\n".join(junos.set_lines(text))
    assert pairs(again) == pairs(text)
    assert junos.inactive(again) == junos.inactive(text) or sorted(junos.inactive(again)) == sorted(junos.inactive(text))


def test_set_lines_twice_is_stable() -> None:
    once = junos.set_lines(BRACES)
    assert junos.set_lines("\n".join(once)) == once


# --- the configuration object --------------------------------------------------------------------

def _write(tmp_path: Path, name: str, text: str) -> str:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return str(p)


@pytest.mark.parametrize("text", [BRACES, SET], ids=["braces", "set"])
def test_load_config_junos(tmp_path: Path, text: str) -> None:
    cfg = load_config(_write(tmp_path, "saved.conf", text), platform="junos")
    assert cfg.device.platform == "junos"
    assert cfg.device.name == "edge1"
    assert cfg.hostname == "edge1"
    assert cfg.has("system services ssh")
    assert cfg.has("host-name")
    assert not cfg.has("system services telnet")
    assert not cfg.has("ntp")
    assert cfg.find("system services") == ["system services ssh root-login deny", "system services netconf ssh"]
    [sec] = cfg.section("interfaces ge-0/0/0")
    assert sec.line == "interfaces ge-0/0/0"
    assert sec.lines == ['description "to core1, port 1"', "unit 0 family inet address 192.0.2.1/30"]
    assert cfg.inactive == ["system services telnet", "interfaces ge-0/0/2"]
    assert len(cfg.warnings) == 1 and "not counted" in cfg.warnings[0]
    assert pairs("\n".join(cfg.set_lines)) == EXPECTED


def test_load_config_junos_without_hostname(tmp_path: Path) -> None:
    cfg = load_config(_write(tmp_path, "core1.conf", "interfaces {\n    lo0 {\n        disable;\n    }\n}\n"), platform="junos")
    assert cfg.device.name == "core1"
    assert cfg.hostname == ""
    assert cfg.warnings == []
    assert cfg.inactive == []


def test_load_config_junos_bad_text_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\bline 2\b"):
        load_config(_write(tmp_path, "bad.conf", "system {\n    host-name edge1\n}\n"), platform="junos")


IOS = "hostname LAB-RTR1\n!\ninterface GigabitEthernet0/0\n ip address 192.0.2.1 255.255.255.0\n!\nend\n"


def test_ios_config_refuses_set_lines_and_inactive(tmp_path: Path) -> None:
    cfg = load_config(_write(tmp_path, "r1.cfg", IOS))
    for name in ("set_lines", "inactive"):
        with pytest.raises(ValueError, match=r"platform 'ios'"):
            getattr(cfg, name)
    assert cfg.warnings == []


SMALL = "## Last commit: 2026-01-01 10:00:00 UTC by admin\nsystem {\n    host-name edge1;\n    services {\n        ssh;\n    }\n}\n"


def _junos(tmp_path: Path, name: str, text: str) -> Config:
    return load_config(_write(tmp_path, name, text), platform="junos")


def test_diff_same_config_in_both_forms(tmp_path: Path) -> None:
    d = diff(_junos(tmp_path, "a.conf", BRACES), _junos(tmp_path, "b.conf", SET))
    assert d.added == [] and d.removed == []


def test_diff_ignores_last_commit_line(tmp_path: Path) -> None:
    other = SMALL.replace("2026-01-01 10:00:00", "2026-02-02 11:11:11").replace("by admin", "by ops")
    d = diff(_junos(tmp_path, "a.conf", SMALL), _junos(tmp_path, "b.conf", other))
    assert d.added == [] and d.removed == []


def test_diff_added_and_removed(tmp_path: Path) -> None:
    b = SMALL.replace("        ssh;\n", "        telnet;\n")
    d = diff(_junos(tmp_path, "a.conf", SMALL), _junos(tmp_path, "b.conf", b))
    assert d.added == ["set system services telnet"]
    assert d.removed == ["set system services ssh"]


def test_diff_deactivate(tmp_path: Path) -> None:
    b = SMALL.replace("        ssh;\n", "        inactive: ssh;\n")
    d = diff(_junos(tmp_path, "a.conf", SMALL), _junos(tmp_path, "b.conf", b))
    assert d.added == ["deactivate system services ssh"]
    assert d.removed == []


# --- the read-only rule of a Junos session -------------------------------------------------------

@pytest.mark.parametrize(
    "command",
    [
        "show version",
        "SHOW version",
        "show configuration",
        "show route",
        "ping 192.0.2.1",
        "ping 192.0.2.1 count 3",
        "traceroute 198.51.100.1",
        "file list /var/tmp",
        "file show /var/log/messages",
        "FILE LIST /var/tmp",
        "show version | display xml",
        "show configuration | display set",
        "show interfaces terse | match ge- | count",
        "show log messages | last 20",
        "show route | find 0.0.0.0",
        "show route | except Local",
        'show log messages | match "a|b"',
        'show log messages | match "x| save y"',
        "ping 192.0.2.1 | match loss",
        "show version|match Junos",
    ],
)
def test_junos_accepted(command: str) -> None:
    assert _check(command, platform="junos") is None


@pytest.mark.parametrize(
    "command",
    [
        "request system reboot",
        "REQUEST system reboot",
        "clear interfaces statistics all",
        "restart routing",
        "test configuration",
        "monitor traffic interface ge-0/0/0",
        "start shell",
        "op myscript",
        "configure",
        "configure private",
        "set cli screen-length 0",
        "edit",
        "file copy /var/tmp/a /var/tmp/b",
        "file delete /var/tmp/a",
        "file rename /var/tmp/a /var/tmp/b",
        "file",
        "",
        "   ",
        "dir",
        "more /var/log/messages",
        "show version | save /var/tmp/a",
        "show version | append /var/tmp/a",
        "show version | tee /var/tmp/a",
        "show version | SAVE /var/tmp/a",
        "show version | trim 10",
        "show version | match x | save /var/tmp/a",
        "show version |save a",
        "show version|save a",
        'show log messages | match "a|b" | save /var/tmp/a',
        "show version\nrequest system reboot",
        "show version\rrequest system reboot",
        "show version\n",
    ],
)
def test_junos_refused(command: str) -> None:
    with pytest.raises(PermissionError):
        _check(command, platform="junos")


def test_ios_unchanged() -> None:
    assert _check("dir", platform="ios") is None
    assert _check("more flash:config.text", platform="ios") is None
    assert _check("show version") is None
    with pytest.raises(PermissionError):
        _check("file list /var/tmp", platform="ios")


@pytest.mark.parametrize(
    "command, sent",
    [
        ("ping 192.0.2.1", "ping 192.0.2.1 count 5"),
        ("ping 192.0.2.1 | match loss", "ping 192.0.2.1 count 5 | match loss"),
        ("ping 192.0.2.1 count 3", "ping 192.0.2.1 count 3"),
        ("ping 192.0.2.1 rapid count 100", "ping 192.0.2.1 rapid count 100"),
        ("ping 192.0.2.1 count 2 | match loss", "ping 192.0.2.1 count 2 | match loss"),
        ("show version", "show version"),
        ("traceroute 198.51.100.1", "traceroute 198.51.100.1"),
        ("show log messages | match ping", "show log messages | match ping"),
    ],
)
def test_junos_command(command: str, sent: str) -> None:
    assert _junos_command(command) == sent


@pytest.mark.parametrize(
    "word, platform",
    [
        ("junos", "junos"),
        ("juniper_junos", "junos"),
        ("juniper", "junos"),
        ("netmiko:juniper_junos", "netmiko:juniper_junos"),
    ],
)
def test_platform_words(word: str, platform: str) -> None:
    assert platforms.from_word(word) == platform


def test_netmiko_name() -> None:
    assert platforms.netmiko_name("junos") == "juniper_junos"

