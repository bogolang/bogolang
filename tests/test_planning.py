"""Address planning (DESIGN.md 21.8): next_free, free_nets and net_of in bogolang/net.py."""
from __future__ import annotations

import time

import pytest

import bogolang.net
from bogolang.net import IP, Net, free_nets, net_of, next_free


def nets(*texts: str) -> list[Net]:
    return [Net(t) for t in texts]


def test_names_exported() -> None:
    assert {"next_free", "free_nets", "net_of"} <= set(bogolang.net.__all__)


# next_free

def test_next_free_lowest_first() -> None:
    b = Net("10.20.30.0/24")
    assert next_free(b, 26, []) == Net("10.20.30.0/26")
    assert next_free(b, 26, nets("10.20.30.0/26")) == Net("10.20.30.64/26")
    assert next_free(b, 26, nets("10.20.30.64/26")) == Net("10.20.30.0/26")
    assert next_free(b, 24, []) == b


def test_next_free_skips_partly_used_slot() -> None:
    # 10.20.30.4/30 spoils the first /28, so the first free /28 is .16
    assert next_free(Net("10.20.30.0/24"), 28, nets("10.20.30.4/30")) == Net("10.20.30.16/28")
    assert next_free(Net("10.20.30.0/24"), 30, nets("10.20.30.4/30")) == Net("10.20.30.0/30")


def test_next_free_ignores_used_outside_block() -> None:
    assert next_free(Net("10.20.30.0/24"), 25, nets("10.20.31.0/24", "192.0.2.0/24")) == Net("10.20.30.0/25")


def test_next_free_overlaps_and_duplicates() -> None:
    used = nets("10.20.30.0/26", "10.20.30.0/26", "10.20.30.32/27", "10.20.30.0/25", "10.20.30.128/27")
    assert next_free(Net("10.20.30.0/24"), 27, used) == Net("10.20.30.160/27")
    assert free_nets(Net("10.20.30.0/24"), used) == nets("10.20.30.160/27", "10.20.30.192/26")


def test_next_free_used_covers_block() -> None:
    with pytest.raises(ValueError, match="no free /30"):
        next_free(Net("10.20.30.0/24"), 30, nets("10.20.0.0/16"))
    assert free_nets(Net("10.20.30.0/24"), nets("10.20.0.0/16")) == []


def test_next_free_block_full_says_how_much_is_used() -> None:
    with pytest.raises(ValueError) as e:
        next_free(Net("10.20.30.0/24"), 25, nets("10.20.30.0/25", "10.20.30.128/26"))
    msg = str(e.value)
    assert "10.20.30.0/24 has no free /25" in msg and "192 of its 256 addresses are used (75%)" in msg
    with pytest.raises(ValueError, match="256 of its 256 addresses are used"):
        next_free(Net("10.20.30.0/24"), 32, nets("10.20.30.0/25", "10.20.30.128/25"))


def test_next_free_slash31_and_slash32() -> None:
    used = nets("10.20.30.0/31", "10.20.30.2/32")
    assert next_free(Net("10.20.30.0/24"), 31, used) == Net("10.20.30.4/31")
    assert next_free(Net("10.20.30.0/24"), 32, used) == Net("10.20.30.3/32")
    assert next_free(Net("192.0.2.7/32"), 32, []) == Net("192.0.2.7/32")
    with pytest.raises(ValueError, match="no free /32"):
        next_free(Net("192.0.2.7/32"), 32, nets("192.0.2.7/32"))
    assert free_nets(Net("192.0.2.6/31"), nets("192.0.2.7/32")) == nets("192.0.2.6/32")


@pytest.mark.parametrize("prefix", [23, 33, -1])
def test_next_free_bad_prefix(prefix: int) -> None:
    with pytest.raises(ValueError, match=f"cannot take a /{prefix} from 10.20.30.0/24: the prefix must be from /24 to /32"):
        next_free(Net("10.20.30.0/24"), prefix, [])


def test_next_free_ipv6() -> None:
    b = Net("2001:db8::/48")
    assert next_free(b, 64, nets("2001:db8::/64", "2001:db8:0:1::/64")) == Net("2001:db8:0:2::/64")
    with pytest.raises(ValueError, match="/48 to /128"):
        next_free(b, 129, [])
    assert next_free(b, 128, nets("2001:db8::/127")) == Net("2001:db8::2/128")


def test_mixing_versions_refused() -> None:
    with pytest.raises(ValueError, match="other version"):
        next_free(Net("10.20.30.0/24"), 26, nets("2001:db8::/64"))
    with pytest.raises(ValueError, match="other version"):
        free_nets(Net("2001:db8::/48"), nets("10.20.30.0/24"))


def test_speed_slash8_into_slash30() -> None:
    block = Net("10.0.0.0/8")
    used = [Net(f"10.{i}.{j}.0/24") for i in range(3) for j in range(256)]  # 768 used: 10.0 to 10.2 full
    used += nets("10.3.0.0/30", "10.3.0.8/29")
    start = time.perf_counter()
    assert next_free(block, 30, used) == Net("10.3.0.4/30")
    assert next_free(block, 16, used) == Net("10.4.0.0/16")
    free = free_nets(block, used)
    assert time.perf_counter() - start < 2
    assert free[0] == Net("10.3.0.4/30") and free[-1] == Net("10.128.0.0/9")


# free_nets

def test_free_nets_nothing_used_gives_block() -> None:
    assert free_nets(Net("10.20.30.0/24"), []) == nets("10.20.30.0/24")
    assert free_nets(Net("2001:db8::/32"), []) == nets("2001:db8::/32")


def test_free_nets_fewest_in_order() -> None:
    assert free_nets(Net("10.20.30.0/24"), nets("10.20.30.64/26")) == nets("10.20.30.0/26", "10.20.30.128/25")
    assert free_nets(Net("10.20.30.0/24"), nets("10.20.30.1/32")) == nets(
        "10.20.30.0/32", "10.20.30.2/31", "10.20.30.4/30", "10.20.30.8/29", "10.20.30.16/28",
        "10.20.30.32/27", "10.20.30.64/26", "10.20.30.128/25")


def test_free_nets_full_is_empty() -> None:
    assert free_nets(Net("10.20.30.0/24"), nets("10.20.30.0/25", "10.20.30.128/25")) == []
    assert free_nets(Net("10.20.30.0/24"), nets("10.20.30.0/24")) == []


def test_free_nets_ipv6() -> None:
    assert free_nets(Net("2001:db8::/62"), nets("2001:db8:0:1::/64")) == nets("2001:db8::/64", "2001:db8:0:2::/63")


# net_of

def test_net_of_mask_and_wildcard() -> None:
    assert net_of(IP("10.20.30.77"), IP("255.255.255.0")) == Net("10.20.30.0/24")
    assert net_of(IP("10.20.30.77"), IP("0.0.0.255")) == Net("10.20.30.0/24")
    assert net_of(IP("10.20.30.77"), IP("255.255.255.252")) == Net("10.20.30.76/30")
    assert net_of(IP("10.20.30.77"), IP("0.0.0.3")) == Net("10.20.30.76/30")
    assert net_of(IP("192.0.2.130"), IP("255.255.255.128")) == Net("192.0.2.128/25")
    assert net_of(IP("192.0.2.130"), IP("0.0.255.255")) == Net("192.0.0.0/16")


def test_net_of_edges() -> None:
    # 255.255.255.255 and 0.0.0.0 read both ways; the subnet mask reading wins
    assert net_of(IP("10.20.30.77"), IP("255.255.255.255")) == Net("10.20.30.77/32")
    assert net_of(IP("10.20.30.77"), IP("0.0.0.0")) == Net("0.0.0.0/0")
    assert net_of(IP("10.20.30.77"), IP("255.255.255.254")) == Net("10.20.30.76/31")
    assert net_of(IP("10.20.30.77"), IP("0.0.0.1")) == Net("10.20.30.76/31")


@pytest.mark.parametrize("mask", ["255.0.255.0", "0.255.0.255", "255.255.255.1", "0.0.0.5"])
def test_net_of_mask_not_contiguous(mask: str) -> None:
    with pytest.raises(ValueError, match="neither a subnet mask .* nor a wildcard .*not contiguous"):
        net_of(IP("10.20.30.77"), IP(mask))


def test_net_of_ipv6_refused() -> None:
    with pytest.raises(ValueError, match="IPv4 only"):
        net_of(IP("2001:db8::1"), IP("255.255.255.0"))
    with pytest.raises(ValueError, match="IPv4 only"):
        net_of(IP("10.20.30.77"), IP("ffff:ffff::"))
