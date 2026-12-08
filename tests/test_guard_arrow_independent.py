"""The read-only guard and the sign '>' (DESIGN.md 74.1), written from the contract, not the code.

Only device._check is called. Nothing connects anywhere.
"""
from __future__ import annotations

import pytest

from bogolang import device

PLAIN = ["ios", "iosxe", "asa", "aireos"]  # '>' is a plain sign there
STRICT = ["nxos", "netmiko:arista_eos", "netmiko:cisco_xr"]  # '>' outside double quotes is refused
NON_JUNOS = PLAIN + STRICT
ALL = NON_JUNOS + ["junos"]

ARROWS = [
    "show running-config > bootflash:x.txt",
    "show running-config >bootflash:x.txt",
    "show running-config>bootflash:x.txt",
    "show running-config >> bootflash:x.txt",
    "show running-config >>bootflash:x.txt",
    "show running-config>>bootflash:x.txt",
    "show running-config | include abc>",  # at the end
    "show running-config | include >abc",  # at the start of a pattern
    "show running-config | include ->",
    'show running-config | grep "a>b" > bootflash:x.txt',  # quoted, then a bare sign
    'show running-config | grep "a" > "x.txt"',
    "show running-config | grep 'a>b'",  # single quotes are not double quotes
]

QUOTED = [
    'show running-config | grep "a>b"',
    'show running-config | grep ">"',
    'show running-config | grep ">>"',
    'show running-config | grep "a>b" | grep "c>>d"',
    'show running-config | grep "x" | grep "->"',
]

UNCLOSED_WITH_ARROW = [
    'show running-config | grep "a>b',
    'show running-config | grep "a" | grep "b>c',
    'show running-config | grep "abc > x.txt',
]

PLAIN_SHOWS = [
    "show version",
    "show running-config",
    "show interfaces",
    "show ip route",
    "show logging",
]


def _message(command: str, platform: str) -> str:
    return (f"'{command}' was refused: on {platform} a '>' can write a file on the device, "
            "and a session is read-only. To search for the sign itself, put the pattern in double quotes.")


# --- nxos and netmiko:NAME ------------------------------------------------------------------

@pytest.mark.parametrize("platform", STRICT)
@pytest.mark.parametrize("command", ARROWS)
def test_strict_refuses_a_bare_arrow_with_the_message(platform: str, command: str) -> None:
    with pytest.raises(PermissionError) as e:
        device._check(command, platform)
    assert str(e.value) == _message(command, platform)


@pytest.mark.parametrize("platform", STRICT)
@pytest.mark.parametrize("command", QUOTED)
def test_strict_accepts_the_arrow_inside_double_quotes(platform: str, command: str) -> None:
    assert device._check(command, platform) is None


@pytest.mark.parametrize("platform", STRICT)
@pytest.mark.parametrize("command", UNCLOSED_WITH_ARROW)
def test_strict_refuses_an_unclosed_quote_with_an_arrow(platform: str, command: str) -> None:
    with pytest.raises(PermissionError):
        device._check(command, platform)


@pytest.mark.parametrize("platform", STRICT)
@pytest.mark.parametrize("command", ['show running-config | grep "abc', 'show logging | grep "a b'])
def test_strict_unclosed_quote_without_arrow_is_not_newly_refused(platform: str, command: str) -> None:
    assert device._check(command, platform) is None


# --- ios, iosxe, asa, aireos ---------------------------------------------------------------

@pytest.mark.parametrize("platform", PLAIN)
@pytest.mark.parametrize("command", ARROWS + QUOTED + UNCLOSED_WITH_ARROW)
def test_plain_platforms_keep_the_arrow_as_a_plain_sign(platform: str, command: str) -> None:
    assert device._check(command, platform) is None


# --- junos keeps its own rule (30.2) ------------------------------------------------------

@pytest.mark.parametrize("command", ARROWS + QUOTED + UNCLOSED_WITH_ARROW)
def test_junos_never_gives_the_new_message(command: str) -> None:
    try:
        device._check(command, "junos")
    except PermissionError as e:
        assert "can write a file on the device, and a session is read-only. To search" not in str(e)


# --- what did not change ---------------------------------------------------------------------

@pytest.mark.parametrize("platform", NON_JUNOS)
@pytest.mark.parametrize("command", [
    "show running-config | redirect bootflash:x.txt",
    "show running-config | tee bootflash:x.txt",
    "show running-config | append bootflash:x.txt",
    "show running-config |redirect bootflash:x.txt",
])
def test_old_pipes_still_refused(platform: str, command: str) -> None:
    with pytest.raises(PermissionError):
        device._check(command, platform)


@pytest.mark.parametrize("platform", ALL)
@pytest.mark.parametrize("command", PLAIN_SHOWS)
def test_plain_shows_accepted_everywhere(platform: str, command: str) -> None:
    assert device._check(command, platform) is None


# DESIGN.md 74.1, the rule added after these tests found the contract silent: a backslash
# before a quote protects nothing, the command is read both ways.
@pytest.mark.parametrize("command", [
    'show logging | grep "a\\">b"',
    'show logging | grep "a\\" > bootflash:x',
])
def test_escaped_quote_does_not_hide_the_sign(command: str) -> None:
    with pytest.raises(PermissionError):
        device._check(command, "nxos")
    device._check(command, "iosxe")  # a plain sign there, as before


def test_escaped_quote_with_no_sign_is_not_refused() -> None:
    device._check('show logging | grep "a\\"b"', "nxos")
