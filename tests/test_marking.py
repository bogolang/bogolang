"""Marking names, every name both ways."""
from __future__ import annotations

import pytest

from bogolang.marking import dscp, dscp_name

NAMES = {
    "default": 0, "EF": 46, "VA": 44,
    "CS0": 0, "CS1": 8, "CS2": 16, "CS3": 24, "CS4": 32, "CS5": 40, "CS6": 48, "CS7": 56,
    "AF11": 10, "AF12": 12, "AF13": 14, "AF21": 18, "AF22": 20, "AF23": 22,
    "AF31": 26, "AF32": 28, "AF33": 30, "AF41": 34, "AF42": 36, "AF43": 38,
}


@pytest.mark.parametrize("name,value", NAMES.items())
def test_both_ways(name: str, value: int) -> None:
    assert dscp(name) == value
    assert dscp(name.lower()) == value and dscp(name.upper()) == value
    assert dscp_name(value) == ("default" if name == "CS0" else name)


def test_aliases_and_spaces() -> None:
    assert dscp("BE") == 0 and dscp("be") == 0 and dscp(" ef ") == 46
    assert dscp("VOICE-ADMIT") == 44 and dscp("voice-admit") == 44 and dscp("Default") == 0


def test_numbers_without_a_name() -> None:
    named = set(NAMES.values())
    for v in range(64):
        if v not in named:
            assert dscp_name(v) == str(v)
    assert dscp_name(7) == "7" and dscp_name(63) == "63"


@pytest.mark.parametrize("bad", ["AF44", "AF51", "CS8", "EF1", "", "46", "AF"])
def test_unknown_name(bad: str) -> None:
    with pytest.raises(ValueError, match="EF, AF11 to AF43, CS0 to CS7"):
        dscp(bad)


@pytest.mark.parametrize("bad", [-1, 64, 255])
def test_out_of_range(bad: int) -> None:
    with pytest.raises(ValueError, match="from 0 to 63"):
        dscp_name(bad)
