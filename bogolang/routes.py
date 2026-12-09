"""Route lookup (DESIGN.md 21.4): the routing table of a device or a snapshot, and its longest match.

The lookup says what the table says. It does not follow a recursive next hop and knows
nothing of policy routing. With BOGO_REPLAY set, nothing connects.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

from bogolang import junosxml, platforms
from bogolang.device import Device, Row, _refusal, _route_rows, ssh
from bogolang.net import IP, Net
from bogolang.snapshot import Snapshot, VrfError, _first, _get, _prefix_len, _read_junos, _read_vrf, _vrf_name

__all__ = ["Route", "RouteTable", "routes", "vrfs"]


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
    is contacted). vrf names a VRF; on Junos the table NAME.inet.0. The answer must prove the table
    of that vrf, else VrfError. An ASA takes no vrf. A table read from a device is given whole or not at all:
    a table that cannot be read whole is a ValueError that says why, most often naming the first line it cannot
    read.
    With BOGO_REPLAY set, the saved output is read."""
    if isinstance(source, Snapshot):  # DESIGN.md 90.48 section 7
        if vrf and isinstance(vrf, str) and vrf in source.vrf_routes:
            rows = source.vrf_routes[vrf]
        else:
            rows = [r for r in source.routes if not vrf or _get(r, "vrf") == vrf]
        if vrf and not rows and vrf not in source.vrfs:  # an empty table would read as "no route": say what it holds
            held = sorted({v for r in source.routes if (v := _get(r, "vrf"))})
            raise VrfError(f"The snapshot of {source.device} holds no route of the vrf '{vrf}'. "
                           + (f"It read the vrfs: {', '.join(source.vrfs)}. snapshot(d, vrfs=[..., \"{vrf}\"]) reads "
                              "it too." if source.vrfs else
                              f"It holds: {', '.join(held)}. snapshot(d, vrfs=[\"{vrf}\"]) reads one." if held else
                              f"It holds the main table only: it was taken with no vrf. snapshot(d, vrfs=[\"{vrf}\"]) "
                              "reads one."), source.device, vrf)
    else:
        platforms.need(source, "routes", "routes()")
        if vrf and source.platform == "asa":
            raise ValueError(f"{source.name} is an ASA, which has no vrf in 'show route'. Call routes() without vrf.")
        if vrf:
            _vrf_name(vrf)
        if source.platform == "nxos" and vrf == "all":  # DESIGN.md 90.48 4.4: one answer that mixes every vrf
            raise VrfError(f"routes: on nxos ({source.name}) the vrf 'all' asks for the routes of every vrf in one "
                           "answer. A route table of Bogolang belongs to one vrf, and a lookup in a mixed table could "
                           "answer with a route of another vrf. Read one vrf at a time, for example: for name in "
                           "vrfs(d): t = routes(d, vrf=name). The global table is read with routes(d), with no vrf.",
                           source.name, vrf)
        command = platforms.command(source, "routes") or ""
        if source.platform == "junos":  # DESIGN.md 30.3: the table inet.0, or NAME.inet.0 proved (90.48 "Step 4c")
            with ssh(source) as s:
                rows = _read_junos(s, source, vrf) if vrf else junosxml.route_rows(s.show(command), "inet.0", vrf)
        else:
            with ssh(source) as s:  # a vrf: only a table the answer proves (DESIGN.md 90.48 4.4)
                rows = _route_rows(_read_vrf(s, source, f"{command} vrf {vrf}", vrf) if vrf else s.show(command))
    return RouteTable([x for x in map(_route, rows) if x is not None])


def vrfs(d: Device) -> list[str]:
    """The names of the VRFs of a device that have an IPv4 table.

    In the order of the device's answer, as the device wrote them; never the global table, never a
    name that starts with __ (the device's own). On ios and iosxe, the VRFs whose protocols hold
    ipv4; on nxos, every VRF but default. On junos, the routing instances that have a table
    NAME.inet.0, never master. ValueError when the device refused the read or its answer
    is not a list of VRFs; never an empty list for an answer that cannot be read.
    With BOGO_REPLAY set, the saved output is read."""
    platforms.need(d, "vrfs", "vrfs()")
    command = platforms.command(d, "vrfs") or ""
    with ssh(d) as s:
        out = s.show(command)
    refused = _refusal(out.text, d.platform)
    if refused:  # DESIGN.md 90.48 5.4: the refusal words with every full stop at the end removed (DECISION 34)
        raise ValueError(f"{d.name} refused '{command}': {refused.rstrip('.')}. Its vrfs could not be listed. "
                         "On a device with no vrf, call snapshot(d) without vrfs.")
    if d.platform == "junos":  # the routing instances with a table NAME.inet.0 (DESIGN.md 90.48 "Step 4c, 6.")
        try:
            info = junosxml.reply(out, "instance-information")
        except RuntimeError as e:  # the reason after "as asked: ", its quoted words without full stops at the end
            why = str(e)[len(f"{out.device.name} did not answer '{out.command}' as asked: "):].removesuffix(".")
            if m := re.fullmatch(r"it said '(.*)'", why, re.DOTALL):
                why = f"it said '{m[1].rstrip('.')}'"
            raise ValueError(f"{d.name} did not answer '{command}' with its list of routing instances: {why}. On a "
                             "device with no vrf, call snapshot(d) without vrfs.") from None
        cores = junosxml.kids(info, "instance-core")
        if "master" not in [junosxml.text(c, "instance-name") for c in cores]:  # Junos lists it (DECISION 57)
            raise ValueError(f"{d.name} did not answer '{command}' with its whole list of routing instances: the "
                             "answer holds no instance 'master', which Junos always lists, so it may have been cut "
                             "short. Read it again.")
        return list(dict.fromkeys(
            n for c in cores if (n := junosxml.text(c, "instance-name")) and n != "master" and not n.startswith("__")
            and any(junosxml.text(r, "irib-name") == f"{n}.inet.0" for r in junosxml.kids(c, "instance-rib"))))
    # blank lines and the exec timestamps that the template itself skips are left out (DECISION 36)
    lines = [x for x in out.text.splitlines() if x.strip() and not re.match(r"Load\s+for\s+|Time\s+source\s+is", x)]
    if d.platform == "nxos":
        header, columns = r"\s*VRF-Name\s+VRF-ID\s+State\s+Reason", "VRF-Name, VRF-ID, State, Reason"
    else:
        header, columns = r"\s*Name\s+Default RD\s+Protocols\s+Interfaces", "Name, Default RD, Protocols, Interfaces"
        if not lines or (len(lines) == 1 and re.match(header, lines[0])):
            return []  # a device with no vrf (DESIGN.md 90.48 5.4, not proven on a device)
    if not any(re.match(header, x) for x in lines):
        first = _first(out.text)
        raise ValueError(f"{d.name} did not answer '{command}' with its list of vrfs: the answer has no header line "
                         f"{columns}. " + (f"It said: '{first}'." if first else "It said nothing.")
                         + " On a device with no vrf, call snapshot(d) without vrfs.")
    if d.platform == "nxos":
        names = [r["name"] for r in out.table()]
        if "default" not in names:  # nxos lists its default vrf: without it the answer was cut short (DECISION 35)
            raise ValueError(f"{d.name} did not answer '{command}' with its whole list of vrfs: the answer holds no "
                             "row for the vrf 'default', which nxos always lists, so it may have been cut short. "
                             f"It said: '{_first(out.text)}'. Read it again.")
        names = [n for n in names if n != "default"]
    else:
        names = [r["name"] for r in out.table() if "ipv4" in r["protocols"].split(",")]
    return list(dict.fromkeys(n for n in names if not n.startswith("__")))
