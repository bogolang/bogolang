"""Address types: IP, Net, IfAddr, MAC, Intf, VlanSet and summarize (DESIGN.md 4.4).

Plain classes on top of the standard ipaddress module. Each constructor takes
one text and raises ValueError with a message meant for the user.
"""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterator

from bogolang.units import refuse

__all__ = ["IP", "Net", "IfAddr", "MAC", "Intf", "VlanSet", "summarize", "next_free", "free_nets", "net_of"]

_Addr = ipaddress.IPv4Address | ipaddress.IPv6Address
_Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class IP:
    """One IPv4 or IPv6 address, such as 192.0.2.101 or 2001:db8::1."""

    __slots__ = ("_a",)

    def __init__(self, text: str) -> None:
        text = text.strip()
        if "/" in text:
            raise ValueError(f"'{text}' has a prefix, but an IP is one address. Use Net for a subnet or IfAddr for an interface address.")
        try:
            self._a: _Addr = ipaddress.IPv6Address(text) if ":" in text else ipaddress.IPv4Address(text)
        except ValueError as e:
            raise ValueError(f"'{text}' is not a valid IP address: {e}") from None

    @property
    def version(self) -> int:
        """4 or 6."""
        return self._a.version

    @property
    def is_private(self) -> bool:
        """True for an address of a private range, as Python's ipaddress says: RFC 1918, loopback,
        link-local, documentation, fc00::/7 and others. 100.64.0.0/10 (carrier NAT) is not private."""
        return self._a.is_private

    def to_python(self) -> _Addr:
        """The same address as a Python ipaddress object, for a package that wants one."""
        return self._a

    def __add__(self, n: int) -> IP:
        if not isinstance(n, int):
            raise refuse("+", self, n)
        try:
            return IP(str(self._a + n))
        except ValueError:
            raise ValueError(f"{self} + {n} goes past the end of the IPv{self.version} address space") from None

    def __sub__(self, n: int) -> IP:
        if not isinstance(n, int):
            raise refuse("-", self, n)
        try:
            return IP(str(self._a - n))
        except ValueError:
            raise ValueError(f"{self} - {n} goes below the start of the IPv{self.version} address space") from None

    def _key(self, other: IP, op: str) -> tuple[int, int]:
        if not isinstance(other, IP):
            raise refuse(op, self, other)
        if self.version != other.version:
            raise TypeError(f"cannot compare IPv{self.version} address {self} with IPv{other.version} address {other}")
        return int(self._a), int(other._a)

    def __lt__(self, other: IP) -> bool:
        a, b = self._key(other, "<")
        return a < b

    def __le__(self, other: IP) -> bool:
        a, b = self._key(other, "<=")
        return a <= b

    def __gt__(self, other: IP) -> bool:
        a, b = self._key(other, ">")
        return a > b

    def __ge__(self, other: IP) -> bool:
        a, b = self._key(other, ">=")
        return a >= b

    def __eq__(self, other: object) -> bool:
        return isinstance(other, IP) and self._a == other._a

    def __hash__(self) -> int:
        return hash(self._a)

    def __repr__(self) -> str:
        return f'IP("{self._a}")'

    def __str__(self) -> str:
        return str(self._a)


class Net:
    """A subnet such as 192.0.2.0/24 or 2001:db8::/32. The host part must be zero."""

    __slots__ = ("_n",)

    def __init__(self, text: str) -> None:
        text = text.strip()
        if "/" not in text:
            raise ValueError(f"'{text}' has no prefix. A subnet is written with one, such as {text}/24 or {text}/32.")
        kind = ipaddress.IPv6Network if ":" in text else ipaddress.IPv4Network
        try:
            self._n: _Network = kind(text)
        except ValueError as e:
            if "host bits" not in str(e):
                raise ValueError(f"'{text}' is not a valid subnet: {e}") from None
            net = kind(text, strict=False)
            raise ValueError(
                f"'{text}' is not a subnet: the host part is not zero. "
                f"It belongs to {net}. Write {net}, or use IfAddr for an interface address."
            ) from None

    @property
    def version(self) -> int:
        """4 or 6."""
        return self._n.version

    @property
    def address(self) -> IP:
        """The network address, the first of the subnet."""
        return IP(str(self._n.network_address))

    @property
    def prefix(self) -> int:
        """The prefix length: 24 for 192.0.2.0/24."""
        return self._n.prefixlen

    @property
    def size(self) -> int:
        """How many addresses the subnet holds, network and broadcast included: 256 for a /24."""
        return self._n.num_addresses

    @property
    def mask(self) -> IP:
        """The subnet mask, such as 255.255.255.0."""
        return IP(str(self._n.netmask))

    @property
    def wildcard(self) -> IP:
        """The wildcard mask of access lists and OSPF, such as 0.0.0.255."""
        return IP(str(self._n.hostmask))

    @property
    def broadcast(self) -> IP:
        """The last address of the subnet."""
        return IP(str(self._n.broadcast_address))

    @property
    def hosts(self) -> Iterator[IP]:
        """The usable addresses one by one, without the network and broadcast addresses (on IPv6, without
        the first address). A /31 or /32 (/127 or /128) gives all its addresses. Made as they are read."""
        # ponytail: each host is parsed again from text; wrap the object directly if a big walk is slow.
        return (IP(str(a)) for a in self._n.hosts())

    def split(self, prefix: int) -> list[Net]:
        """The subnets of that longer prefix, in order: Net("192.0.2.0/24").split(26) gives four /26.
        ValueError for a prefix not longer than this one, or for more than 65536 pieces."""
        top = self._n.max_prefixlen
        if not self.prefix < prefix <= top:
            raise ValueError(f"cannot split {self} into /{prefix}: the new prefix must be longer than /{self.prefix} and at most /{top}")
        if prefix - self.prefix > 16:
            raise ValueError(f"splitting {self} into /{prefix} gives {2 ** (prefix - self.prefix)} pieces, more than the limit of 65536")
        return [Net(str(n)) for n in self._n.subnets(new_prefix=prefix)]

    def overlaps(self, other: Net) -> bool:
        """True when the two subnets share at least one address. An IPv4 and an IPv6 subnet never overlap."""
        return self.version == other.version and self._n.overlaps(other._n)

    def to_python(self) -> _Network:
        """The same subnet as a Python ipaddress object, for a package that wants one."""
        return self._n

    def __contains__(self, item: IP | Net) -> bool:
        if isinstance(item, IP):
            return item.version == self.version and item.to_python() in self._n
        if isinstance(item, Net):
            return item.prefix >= self.prefix and item.address in self
        return False

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Net) and self._n == other._n

    def __hash__(self) -> int:
        return hash(self._n)

    def __repr__(self) -> str:
        return f'Net("{self._n}")'

    def __str__(self) -> str:
        return str(self._n)


class IfAddr:
    """An address with its prefix, as on an interface, such as 192.0.2.101/24."""

    __slots__ = ("_i",)

    def __init__(self, text: str) -> None:
        text = text.strip()
        if "/" not in text:
            raise ValueError(f"'{text}' has no prefix. An interface address is written with one, such as {text}/24.")
        try:
            self._i: ipaddress.IPv4Interface | ipaddress.IPv6Interface = (
                ipaddress.IPv6Interface(text) if ":" in text else ipaddress.IPv4Interface(text)
            )
        except ValueError as e:
            raise ValueError(f"'{text}' is not a valid interface address: {e}") from None

    @property
    def ip(self) -> IP:
        """The address alone: 192.0.2.10 for 192.0.2.10/24."""
        return IP(str(self._i.ip))

    @property
    def net(self) -> Net:
        """The subnet it is in: 192.0.2.0/24 for 192.0.2.10/24."""
        return Net(str(self._i.network))

    @property
    def prefix(self) -> int:
        """The prefix length: 24 for 192.0.2.10/24."""
        return self._i.network.prefixlen

    def __eq__(self, other: object) -> bool:
        return isinstance(other, IfAddr) and self._i == other._i

    def __hash__(self) -> int:
        return hash(self._i)

    def __repr__(self) -> str:
        return f'IfAddr("{self._i}")'

    def __str__(self) -> str:
        return str(self._i)


_MAC_RE = re.compile(r"[0-9a-f]{2}([:-])[0-9a-f]{2}(\1[0-9a-f]{2}){4}|[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}")


class MAC:
    """A MAC address: 00:1a:2b:3c:4d:5e, 00-1A-2B-3C-4D-5E or 001a.2b3c.4d5e."""

    __slots__ = ("_h",)

    def __init__(self, text: str) -> None:
        low = text.strip().lower()
        if not _MAC_RE.fullmatch(low):
            digits = len(re.findall(r"[0-9a-f]", low))
            hint = f" It has {digits} hex digits, a MAC has 12." if digits != 12 else ""
            raise ValueError(
                f"'{text}' is not a MAC address.{hint} Write it as 00:1a:2b:3c:4d:5e, 00-1A-2B-3C-4D-5E or 001a.2b3c.4d5e."
            )
        self._h: str = re.sub(r"[:.-]", "", low)

    @property
    def cisco(self) -> str:
        """The address in the Cisco form, 001a.2b3c.4d5e. str() gives 00:1a:2b:3c:4d:5e."""
        h = self._h
        return f"{h[0:4]}.{h[4:8]}.{h[8:12]}"

    @property
    def oui(self) -> str:
        """The maker's part, the first three bytes, as 00:1a:2b. vendor() gives the maker's name."""
        return str(self)[:8]

    def __eq__(self, other: object) -> bool:
        return isinstance(other, MAC) and self._h == other._h

    def __hash__(self) -> int:
        return hash(self._h)

    def __repr__(self) -> str:
        return f'MAC("{self}")'

    def __str__(self) -> str:
        return ":".join(self._h[i:i + 2] for i in range(0, 12, 2))


# Long name and short name of each known kind of interface.
_KINDS = [
    ("FastEthernet", "Fa"), ("GigabitEthernet", "Gi"), ("TwoGigabitEthernet", "Tw"),
    ("FiveGigabitEthernet", "Fi"), ("TenGigabitEthernet", "Te"), ("TwentyFiveGigE", "Twe"),
    ("FortyGigabitEthernet", "Fo"), ("HundredGigE", "Hu"), ("Ethernet", "Eth"),
    ("Port-channel", "Po"), ("Vlan", "Vl"), ("Loopback", "Lo"), ("Tunnel", "Tu"),
    ("Serial", "Se"), ("Management", "Mgmt"),
]
_INTF_RE = re.compile(r"([A-Za-z][A-Za-z-]*)(\s*)(\d+(?:[/.:]\d+)*)?")
_EXACT_RE = re.compile(r"([A-Za-z][A-Za-z-]*)(?:\d+(?:[/:]\d+)*)?(?:\.\d+)?")


def _kind(word: str) -> tuple[str, str]:
    """(long, short) for a kind as written. Exact names first, then a unique start of a long name.
    A start of Port-channel must reach its hyphen: "Port 1" of a telephone is not Po1 (DESIGN.md 81.2)."""
    w = word.lower()
    for long, short in _KINDS:
        if w in (long.lower(), short.lower()):
            return long, short
    found = [k for k in _KINDS if k[0].lower().startswith(w) and ("-" in w or "-" not in k[0])]
    return found[0] if len(found) == 1 else (word, word)


class Intf:
    """An interface name. Gi1/0/24 and GigabitEthernet1/0/24 are the same interface."""

    __slots__ = ("_long", "_short", "_rest", "_numbers")

    def __init__(self, text: str) -> None:
        m = _INTF_RE.fullmatch(text.strip())
        if m is None:
            raise ValueError(f"'{text}' is not an interface name. Write a kind then numbers, such as Gi1/0/24 or Vlan10.")
        self._long, self._short = _kind(m.group(1))
        rest = m.group(3) or ""
        self._numbers: tuple[int, ...] = tuple(int(x) for x in re.findall(r"\d+", rest))
        self._rest: str = re.sub(r"\d+", lambda d: str(int(d.group())), rest)
        if self._long == m.group(1) and self._long not in (k[0] for k in _KINDS):
            self._rest = m.group(2) + self._rest  # an unknown kind is kept as written: "Port 1" stays "Port 1"

    @classmethod
    def exact(cls, text: str) -> Intf:
        """A name kept exactly as written, with no IOS reading of its kind (DESIGN.md 30.3).
        For Junos names: ge-0/0/0, et-0/0/48:1, ae0, lo0, irb.100, ge-0/0/0.100."""
        t = text.strip()
        m = _EXACT_RE.fullmatch(t)
        if m is None:
            raise ValueError(f"'{text}' is not an interface name. Write a kind then numbers, such as ge-0/0/0, "
                             "ae0 or irb.100.")
        self = cls.__new__(cls)
        self._long = self._short = m.group(1)
        self._rest = t[len(m.group(1)):]
        self._numbers = tuple(int(x) for x in re.findall(r"\d+", self._rest))
        return self

    @property
    def short(self) -> str:
        """The short name, such as Gi1/0/24. str() gives the same."""
        return self._short + self._rest

    @property
    def long(self) -> str:
        """The long name, such as GigabitEthernet1/0/24."""
        return self._long + self._rest

    @property
    def kind(self) -> str:
        """The long kind, such as GigabitEthernet. A kind Bogolang does not know is kept as written."""
        return self._long

    @property
    def numbers(self) -> tuple[int, ...]:
        """The numbers of the name: (1, 0, 24) for Gi1/0/24."""
        return self._numbers

    def _key(self) -> tuple[str, tuple[int, ...]]:
        return self._long.lower(), self._numbers

    def __lt__(self, other: Intf) -> bool:
        if not isinstance(other, Intf):
            raise refuse("<", self, other)
        return self._key() < other._key()

    def __le__(self, other: Intf) -> bool:
        if not isinstance(other, Intf):
            raise refuse("<=", self, other)
        return self._key() <= other._key()

    def __gt__(self, other: Intf) -> bool:
        if not isinstance(other, Intf):
            raise refuse(">", self, other)
        return self._key() > other._key()

    def __ge__(self, other: Intf) -> bool:
        if not isinstance(other, Intf):
            raise refuse(">=", self, other)
        return self._key() >= other._key()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Intf) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __repr__(self) -> str:
        return f'Intf("{self.short}")'

    def __str__(self) -> str:
        return self.short


def _compact(vlans: frozenset[int]) -> str:
    """10,11,12,30 -> '10-12,30'."""
    parts: list[str] = []
    run: list[int] = []
    for v in sorted(vlans):
        if run and v != run[-1] + 1:
            parts.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
            run = []
        run.append(v)
    if run:
        parts.append(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]))
    return ",".join(parts)


def _vlan(word: str, text: str) -> int:
    if not word.isdigit():
        raise ValueError(f"'{word}' in '{text}' is not a VLAN number. Write numbers and ranges, such as 10-20,30.")
    n = int(word)
    if not 1 <= n <= 4094:
        raise ValueError(f"VLAN {n} in '{text}' is out of range. VLAN numbers are 1 to 4094.")
    return n


class VlanSet:
    """A set of VLAN numbers written as a list, such as 10-20,30."""

    __slots__ = ("_v",)

    def __init__(self, text: str) -> None:
        found: set[int] = set()
        if text.strip():
            for part in text.split(","):
                lo, dash, hi = (p.strip() for p in part.partition("-"))
                a = _vlan(lo, text)
                b = _vlan(hi, text) if dash else a
                if a > b:
                    raise ValueError(f"the range {a}-{b} in '{text}' is reversed. Write {b}-{a}.")
                found.update(range(a, b + 1))
        self._v: frozenset[int] = frozenset(found)

    def __contains__(self, vlan: int) -> bool:
        return isinstance(vlan, int) and vlan in self._v  # "in" asks, it never refuses: a list is just not in it

    def __len__(self) -> int:
        return len(self._v)

    def __iter__(self) -> Iterator[int]:
        return iter(sorted(self._v))

    def __add__(self, other: VlanSet) -> VlanSet:
        if not isinstance(other, VlanSet):
            raise refuse("+", self, other)
        return VlanSet(_compact(self._v | other._v))

    def __sub__(self, other: VlanSet) -> VlanSet:
        if not isinstance(other, VlanSet):
            raise refuse("-", self, other)
        return VlanSet(_compact(self._v - other._v))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, VlanSet) and self._v == other._v

    def __hash__(self) -> int:
        return hash(self._v)

    def __repr__(self) -> str:
        return f'VlanSet("{self}")'

    def __str__(self) -> str:
        return _compact(self._v)


def summarize(nets: list[Net]) -> list[Net]:
    """The shortest list of subnets that covers the same addresses."""
    if len({n.version for n in nets}) > 1:
        raise ValueError("cannot summarize IPv4 and IPv6 subnets together. Summarize each version on its own.")
    py = [n.to_python() for n in nets]
    v4 = [p for p in py if isinstance(p, ipaddress.IPv4Network)]
    v6 = [p for p in py if isinstance(p, ipaddress.IPv6Network)]
    out: list[_Network] = [*ipaddress.collapse_addresses(v4), *ipaddress.collapse_addresses(v6)]
    return [Net(str(n)) for n in out]


# Address planning (DESIGN.md 21.8). Addresses are worked as whole numbers, so a /8 cut
# into /30 is a few sums per gap, never a walk over every candidate.

def _gaps(block: Net, used: list[Net]) -> tuple[list[tuple[int, int]], int]:
    """The free ranges of the block as (first, last) numbers, and how many addresses are used."""
    if any(u.version != block.version for u in used):
        raise ValueError(f"{block} is IPv{block.version}, but the used list holds a subnet of the other version. Plan each version on its own.")
    lo, hi = int(block.address.to_python()), int(block.broadcast.to_python())
    taken = sorted((max(lo, int(u.address.to_python())), min(hi, int(u.broadcast.to_python())))
                   for u in used if u.overlaps(block))
    gaps: list[tuple[int, int]] = []
    count, at = 0, lo  # at = first address not yet known to be used
    for a, b in taken:
        if a > at:
            gaps.append((at, a - 1))
        if b >= at:
            count += b - max(a, at) + 1
            at = b + 1
    if at <= hi:
        gaps.append((at, hi))
    return gaps, count


def _addr(version: int, n: int) -> _Addr:
    return ipaddress.IPv4Address(n) if version == 4 else ipaddress.IPv6Address(n)


def next_free(block: Net, prefix: int, used: list[Net]) -> Net:
    """The first subnet of that prefix length in the block that overlaps no used subnet."""
    top = block.to_python().max_prefixlen
    if not block.prefix <= prefix <= top:
        raise ValueError(f"cannot take a /{prefix} from {block}: the prefix must be from /{block.prefix} to /{top}.")
    size = 1 << (top - prefix)
    gaps, count = _gaps(block, used)
    for a, b in gaps:
        start = -(-a // size) * size  # first boundary of that size at or after a
        if start + size - 1 <= b:
            return Net(f"{_addr(block.version, start)}/{prefix}")
    raise ValueError(f"{block} has no free /{prefix}: {count} of its {block.size} addresses are used ({100 * count // block.size}%).")


def free_nets(block: Net, used: list[Net]) -> list[Net]:
    """The free space of the block as the fewest subnets, in address order."""
    gaps, _ = _gaps(block, used)
    out: list[Net] = []
    for a, b in gaps:
        nets = ipaddress.summarize_address_range(_addr(block.version, a), _addr(block.version, b))
        out += [Net(str(n)) for n in nets]
    return out


def net_of(address: IP, mask: IP) -> Net:
    """The network that holds the address, from a subnet mask (255.255.255.0) or a wildcard (0.0.0.255)."""
    if address.version != 4 or mask.version != 4:
        raise ValueError(f"net_of works on IPv4 only for now; {address if address.version != 4 else mask} is IPv6. Write the IPv6 subnet as a Net.")
    m = int(mask.to_python())
    if (m ^ 0xFFFFFFFF) & ((m ^ 0xFFFFFFFF) + 1) == 0:  # ones then zeros: a subnet mask (0.0.0.0 counts as /0)
        prefix = 32 - (m ^ 0xFFFFFFFF).bit_length()
    elif m & (m + 1) == 0:  # zeros then ones: a wildcard
        prefix = 32 - m.bit_length()
    else:
        raise ValueError(f"{mask} is neither a subnet mask such as 255.255.255.0 nor a wildcard such as 0.0.0.255: its bits are not contiguous.")
    return Net(str(ipaddress.IPv4Network(f"{address}/{prefix}", strict=False)))
