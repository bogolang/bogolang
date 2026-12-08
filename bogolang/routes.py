"""Route lookup (DESIGN.md 21.4): the routing table of a device or a snapshot, and its longest match.

The lookup says what the table says. It does not follow a recursive next hop and knows
nothing of policy routing. With BOGO_REPLAY set, nothing connects.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

from bogolang import junosxml, platforms
from bogolang.device import Device, Row, ssh
from bogolang.net import IP, Net
from bogolang.snapshot import Snapshot, _get, _prefix_len

__all__ = ["Route", "RouteTable", "routes"]


class Route:
    """One route of a routing table.

    net: the destination subnet
    protocol: the device's code, such as C, S, O or "O E2"
    next_hop: the next-hop address; None for a connected route or one with no next hop
    interface: the outgoing interface as the device wrote it, or empty
    distance: the administrative distance; 1 for a static the device shows none for, else 0 when not shown
    metric: the metric, 0 when not shown"""

    __slots__ = ("net", "protocol", "next_hop", "interface", "distance", "metric", "_drop")

    def __init__(self, net: Net, protocol: str, next_hop: IP | None = None, interface: str = "",
                 distance: int = 0, metric: int = 0) -> None:
        self.net = net
        self.protocol = protocol
        self.next_hop = next_hop
        self.interface = interface
        self.distance = distance
        self.metric = metric
        self._drop = "discard" if interface.lower() == "null0" else ""  # Junos: discard or reject

    def __str__(self) -> str:
        # what the device does with the traffic, said alike on IOS and Junos (DESIGN.md 81.6)
        if self._drop == "reject":
            return f"{self.protocol} {self.net} rejects the traffic: the sender is told it cannot be reached"
        if self._drop:
            return f"{self.protocol} {self.net} discards the traffic" + (f", {self.interface}" if self.interface else "")
        if self.next_hop is None and not self.interface:
            return f"{self.protocol} {self.net} has no next hop"
        if self.next_hop is None:
            return f"{self.protocol} {self.net} is directly connected" + (f", {self.interface}" if self.interface else "")
        return f"{self.protocol} {self.net} via {self.next_hop}" + (f", {self.interface}" if self.interface else "")

    __repr__ = __str__


class RouteTable:
    """The routes of one table, from routes(). .routes is the list; len() and a for loop work on it.
    The lookup says what the table says: it does not follow a recursive next hop."""

    def __init__(self, routes: list[Route]) -> None:
        self.routes = routes
        # (IP version, prefix length) -> network as a number -> the routes of that network
        self._index: dict[tuple[int, int], dict[int, list[Route]]] = {}
        for r in routes:
            n = r.net.to_python()
            self._index.setdefault((n.version, n.prefixlen), {}).setdefault(int(n.network_address), []).append(r)
        self._lengths = sorted(self._index, key=lambda k: -k[1])

    def lookup_all(self, ip: IP) -> list[Route]:
        """Every route of the longest match for ip, such as the equal-cost paths. Empty when none matches."""
        a = ip.to_python()
        bits = a.max_prefixlen
        for version, plen in self._lengths:
            if version != a.version:
                continue
            key = int(a) >> (bits - plen) << (bits - plen)
            found = self._index[(version, plen)].get(key)
            if found:
                return list(found)
        return []

    def lookup(self, ip: IP) -> Route | None:
        """The longest match for ip (the first one when there are several), or None when no route matches."""
        found = self.lookup_all(ip)
        return found[0] if found else None

    def __len__(self) -> int:
        return len(self.routes)

    def __iter__(self) -> Iterator[Route]:
        return iter(self.routes)

    def __repr__(self) -> str:
        return f"RouteTable({len(self.routes)} routes)"


def _number(text: str, default: int) -> int:
    return int(text) if text.isdigit() else default


def _route(r: Row) -> Route | None:
    """One parsed row (IOS, ASA or NX-OS columns), or None when it does not make a route."""
    try:
        net = Net(f"{_get(r, 'network')}/{_prefix_len(r)}")
        hop = _get(r, "nexthop_ip", "nexthopip")
        # NX-OS writes its own address as the next hop of a direct or local route: connected, as on IOS
        next_hop = IP(hop) if hop and _get(r, "protocol") not in ("direct", "local") else None
    except ValueError:
        return None
    protocol = " ".join(x for x in (_get(r, "protocol"), _get(r, "type")) if x)
    # the device shows no [distance/metric] for C, L and a static to an interface; a static is 1
    route = Route(net, protocol, next_hop, _get(r, "nexthop_if", "nexthopif"),
                  _number(_get(r, "distance"), 1 if protocol == "S" else 0), _number(_get(r, "metric"), 0))
    kind = _get(r, "nexthop_type").lower()  # Junos: Discard or Reject
    if kind in ("discard", "reject"):
        route._drop = kind
    return route


def routes(source: Device | Snapshot, vrf: str = "") -> RouteTable:
    """The routing table of a device, read over a read-only session, or of a saved snapshot (no device
    is contacted). vrf names a VRF; on Junos the table NAME.inet.0. An ASA takes no vrf.
    With BOGO_REPLAY set, the saved output is read."""
    if isinstance(source, Snapshot):
        rows = [r for r in source.routes if not vrf or _get(r, "vrf") == vrf]
        if vrf and not rows:  # an empty table would read as "no route": say what the snapshot holds
            held = sorted({v for r in source.routes if (v := _get(r, "vrf"))})
            raise ValueError(f"The snapshot of {source.device} holds no route of the vrf '{vrf}'. "
                             + (f"It holds: {', '.join(held)}." if held else
                                "It holds the main table only: a snapshot reads no vrf."))
    else:
        platforms.need(source, "routes", "routes()")
        if vrf and source.platform == "asa":
            raise ValueError(f"{source.name} is an ASA, which has no vrf in 'show route'. Call routes() without vrf.")
        if vrf and not re.fullmatch(r"[\w.:-]+", vrf):
            raise ValueError(f"'{vrf}' is not a vrf name: use letters, digits, '_', '-', '.' or ':'.")
        command = platforms.command(source, "routes") or ""
        if source.platform == "junos":  # DESIGN.md 30.3: the table inet.0, or NAME.inet.0 for a vrf
            if vrf:
                command = command.replace(" |", f" table {vrf}.inet.0 |", 1)
            with ssh(source) as s:
                rows = junosxml.route_rows(s.show(command), f"{vrf}.inet.0" if vrf else "inet.0", vrf)
        else:
            with ssh(source) as s:
                rows = s.show(command + (f" vrf {vrf}" if vrf else "")).table()
    return RouteTable([x for x in map(_route, rows) if x is not None])
