"""Route lookup (DESIGN.md 21.4): the routing table of a device or a snapshot, and its longest match.

The lookup says what the table says. It does not follow a recursive next hop and knows
nothing of policy routing. With BOGO_REPLAY set, nothing connects.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterator
from pathlib import Path

from bogolang import junosxml, platforms
from bogolang.device import Device, Output, Row, Session, _ipv6_rows, _refusal, _route_rows, _slug, ssh
from bogolang.net import IP, Net
from bogolang.snapshot import (Snapshot, VrfError, _asked, _first, _get, _no_ipv6, _prefix_len, _read_junos, _read_vrf,
                               _saved, _u13, _vrf_name)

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
        if self._drop == "receive":  # the device takes the packets in, for its own use (DESIGN.md 91.2 step 1b)
            return f"{self.protocol} {self.net} receives the traffic itself" + (f", {self.interface}" if self.interface else "")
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
    The lookup says what the table says: it does not follow a recursive next hop.

    families: the families read, (4, 6), (4,) or (6,); None for a table built without it, which
    answers every lookup, as version 0.3.0 did
    ipv6_unread: why the IPv6 routes are not in a table with families (4,), else ""
    ipv4, ipv6: a table of the routes of one family, in order

    A lookup of a family the table was not read for raises ValueError, never None."""

    # the defaults of a table built by hand, and of one pickled by version 0.3.0 (DESIGN.md 91.2 1b-3)
    families: tuple[int, ...] | None = None
    ipv6_unread = ""
    _origin = "hand"  # device, snapshot, ipv4 (t.ipv4), ipv6 (t.ipv6) or hand: the words of M19 only
    _device = ""
    _v4: RouteTable | None = None
    _v6: RouteTable | None = None

    def __init__(self, routes: list[Route], *, families: tuple[int, ...] | None = None, ipv6_unread: str = "") -> None:
        # members of type int only: (4.0,) and (True,) compare equal to a good value (91.7 ruling B16)
        if families not in (None, (4,), (6,), (4, 6)) or any(type(f) is not int for f in families or ()):
            raise ValueError(f"RouteTable: families is None, (4,), (6,) or (4, 6), not {families!r}.")
        if families == (4,) and not ipv6_unread:
            raise ValueError("RouteTable: families=(4,) needs ipv6_unread, the reason the IPv6 routes are not there. "
                             "Give it, or leave families out.")
        if families is not None:
            self.families = families
        if ipv6_unread:
            self.ipv6_unread = ipv6_unread
        self.routes = routes
        # (IP version, prefix length) -> network as a number -> the routes of that network
        self._index: dict[tuple[int, int], dict[int, list[Route]]] = {}
        for r in routes:
            n = r.net.to_python()
            self._index.setdefault((n.version, n.prefixlen), {}).setdefault(int(n.network_address), []).append(r)
        self._lengths = sorted(self._index, key=lambda k: -k[1])

    def _unread(self, version: int, asked: str) -> ValueError:
        """M19 (DESIGN.md 91.2 section 8): raised by families, worded by the origin. asked: the call, such as
        lookup(2001:db8::1), or "" for t.ipv4 and t.ipv6."""
        then = f"{asked} cannot say whether a route exists." if asked else f"Its IPv{version} routes cannot be given."
        of = f" of {self._device}" if self._device else ""
        if self._origin in ("device", "snapshot"):
            where = "routing table" if self._origin == "device" else "routing table built from a snapshot"
            return ValueError(f"The {where}{of} was not read for IPv6: {self.ipv6_unread}. {then}")
        if self._origin in ("ipv4", "ipv6"):
            held = 4 if self._origin == "ipv4" else 6
            then = (f"{asked} cannot say whether an IPv{version} route exists" if asked
                    else f"Its IPv{version} routes cannot be given")
            return ValueError(f"This table holds the IPv{held} routes{of} only (t.ipv{held}). {then}; use the whole table.")
        why = f": {self.ipv6_unread}" if self.ipv6_unread and version == 6 else ""
        then = (f"{asked} cannot say whether an IPv{version} route exists" if asked
                else f"Its IPv{version} routes cannot be given")
        return ValueError(f"This table was built with families {self.families}. {then}{why}.")

    def _family(self, version: int) -> RouteTable:
        """t.ipv4 and t.ipv6: built once and kept (DESIGN.md 91.2 1b-3)."""
        if self.families is not None and version not in self.families:
            raise self._unread(version, "")
        if self._origin == f"ipv{version}":
            return self
        kept = self._v4 if version == 4 else self._v6
        if kept is None:
            kept = RouteTable([r for r in self.routes if r.net.version == version])
            if self.families is not None:
                kept.families = (version,)
            kept._origin, kept._device = f"ipv{version}", self._device
            if version == 4:
                self._v4 = kept
            else:
                self._v6 = kept
        return kept

    @property
    def ipv4(self) -> RouteTable:
        """The IPv4 routes, in order, as a table. ValueError on a table not read for IPv4."""
        return self._family(4)

    @property
    def ipv6(self) -> RouteTable:
        """The IPv6 routes, in order, as a table. ValueError on a table not read for IPv6."""
        return self._family(6)

    def lookup_all(self, ip: IP) -> list[Route]:
        """Every route of the longest match for ip, such as the equal-cost paths. Empty when none matches.
        ValueError when the table was not read for the family of ip."""
        return self._all(ip, "lookup_all")

    def _all(self, ip: IP, call: str) -> list[Route]:
        if self.families is not None and ip.version not in self.families:
            raise self._unread(ip.version, f"{call}({ip})")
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
        """The longest match for ip (the first one when there are several), or None when no route matches.
        ValueError when the table was not read for the family of ip."""
        found = self._all(ip, "lookup")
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
    if _get(r, "nexthop_type") == "receive":  # the word of the IPv6 reader only, before the Null0 rule (91.2 step 1b)
        route._drop = "receive"
    return route


def _table(routes: list[Route], families: tuple[int, ...] | None, unread: str, origin: str, device: str) -> RouteTable:
    """A table read from a device or a snapshot: its families, its reason and where it came from (91.2 1b-3)."""
    t = RouteTable(routes)
    t.families, t._origin, t._device = families, origin, device
    if unread:
        t.ipv6_unread = unread
    return t


def _read6(s: Session, d: Device, command: str, vrf: str, see: str = "routes") -> Output | str:
    """Send an IPv6 command after every other one (G8): its answer, or the reason it was not read (U8, U6). An
    Exception of the read is a reason, never raised. see: what U8 says the saved answers would show; "addresses" for
    the list of IPv6 interfaces of a snapshot (U8a, DESIGN.md 91.10 1f-5)."""
    replay = os.environ.get("BOGO_REPLAY")
    if replay:  # 1b-8: a folder saved by 0.3.0 has no file for it: not sent, no record row (D2)
        f = Path(replay) / d.name / f"{_slug(command)}.txt"
        if not f.exists():  # 91.7 ruling B2: U8 only when nothing exists there; a folder or a bad file is U6
            return (f"there is no saved answer for '{command}' under --replay (the file needed is {f}; save the "
                    f"answers again with --save-replay to see the IPv6 {see})")
        try:  # 91.7 ruling B12: a folder, or a file that cannot be opened, is U6 with its own error; not sent, no row
            open(f, "rb").close()
        except OSError as e:
            return f"reading '{command}' failed: {type(e).__name__}: {e}".rstrip(".")
    try:
        out = s._read(command, warn=False)  # G7: M33 is the one line
    except Exception as e:  # U6; KeyboardInterrupt and the other BaseExceptions go through
        return f"reading '{command}' failed: {type(e).__name__}: {e}".rstrip(".")
    if vrf:
        _saved(d, command, vrf)  # 1b-6
    return out


def _ipv6(s: Session, d: Device, vrf: str) -> tuple[list[Row], str]:
    """The IPv6 part of routes(d) on ios and iosxe: its rows and "", or no row and the reason it was not read
    (DESIGN.md 91.2 step 1b)."""
    out = _read6(s, d, f"show ipv6 route vrf {vrf}" if vrf else "show ipv6 route", vrf)
    return ([], out) if isinstance(out, str) else _ipv6_rows(out, vrf)


def _junos6(out: Output, table: str, vrf: str) -> tuple[list[Row], str]:
    """The rows of the IPv6 table of a Junos answer and "", or no row and the reason it was not read (DESIGN.md
    91.10 1c-2, 1c-4): U11 for a route that cannot be read, U12 for a global answer with no inet6.0, U13 for a
    vrf's answer that is not a readable table X.inet6.0. A vrf's answer with no table and no error (J2) is an
    instance with no IPv6 table: no row and "" (P7a)."""
    replay = os.environ.get("BOGO_REPLAY")
    saved = Path(replay or ".") / out.device.name / (_slug(out.command) + ".txt")
    tail = f"; under --replay this answer is the saved file {saved}" if replay else ""
    bad = f"the answer to '{out.command}' is not a route table '{table}' Bogolang reads: "  # U13
    try:
        root = junosxml.reply(out, "rpc-reply")
    except RuntimeError as e:  # only a vrf's answer can fail here: the global one was read for IPv4 first
        return [], f"{bad}{_asked(e, out)}{tail}"
    info = next((x for x in root.iter() if junosxml._local(x.tag) == "route-information"), None)
    names = list(dict.fromkeys(n for t in (junosxml.kids(info, "route-table") if info is not None else [])
                               if (n := junosxml.text(t, "table-name"))))  # as _read_junos: each name once
    if table in names:
        try:
            return junosxml.route_rows(out, table, vrf, version=6), ""
        except ValueError as e:  # U11: route_rows gives the destination in dest
            return [], (f"the table {table} of the answer to '{out.command}' holds a route Bogolang cannot read, "
                        f"destination '{getattr(e, 'dest', '')}'{tail}")
    if not vrf:  # U12 (D53)
        return [], f"the answer to '{out.command}' holds no table {table}{tail}"
    error = next((x for x in root.iter() if junosxml._local(x.tag) == "route-table-error"), None)
    if info is not None and not names and error is None:  # the J2 form: X has no IPv6 table (91.10 1c-4 as amended by P7a)
        return [], ""
    return [], f"{bad}{_u13(out, info, names, error)}{tail}"


def _m33(name: str, vrf: str, why: str) -> None:
    """M33 (91.2 section 8): the one line when IPv6 was asked and not read."""
    print(f"warning: {name}: the IPv6 routing table{f" of the vrf '{vrf}'" if vrf else ''} was not "
          f"read: {why}. The IPv4 table is given; an IPv6 lookup on it is an error.", file=sys.stderr)


def routes(source: Device | Snapshot, vrf: str = "") -> RouteTable:
    """The routing table of a device, read over a read-only session, or of a saved snapshot (no device
    is contacted). vrf names a VRF; on Junos the table NAME.inet.0. The answer must prove the table
    of that vrf, else VrfError. An ASA takes no vrf. A table read from a device is given whole or not at all:
    a table that cannot be read whole is a ValueError that says why, most often naming the first line it cannot
    read. On ios, iosxe and junos the table holds both families, the IPv6 routes after the IPv4 ones; when the
    IPv6 part cannot be read whole, the IPv4 table is given with families (4,), its reason in ipv6_unread and one
    warning line. On junos the IPv6 routes of routes(d) are the table inet6.0 of the same answer, and those of
    a vrf the table NAME.inet6.0, asked once NAME.inet.0 proved the vrf; an answer with no table and no error
    there is a vrf with no IPv6 table: no IPv6 row, families (4, 6). On nxos and asa the IPv4 routes only, with
    families (4,) and the reason in ipv6_unread, so an IPv6 lookup is an error. From a snapshot, the families and
    the reason of the snapshot; a snapshot with no families (one saved by an earlier version, one of nxos, asa or
    aireos, or one built by a program) gives families (4,).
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
            if not vrf:  # both families from one answer, IPv4 whole or not at all, first (DESIGN.md 91.10 1c-1)
                with ssh(source) as s:
                    out = s.show(command)
                rows = junosxml.route_rows(out, "inet.0", vrf)
                rows6, why = _junos6(out, "inet6.0", vrf)
            else:  # 1c-4: the IPv6 table is asked only once the IPv4 one proved the instance
                s = ssh(source)
                try:  # a vrf with IPv6 only is proved by its IPv6 table, kept in proofs (DESIGN.md 91.16, 1f-3)
                    proofs: dict[str, Output] = {}
                    rows = _read_junos(s, source, vrf, proofs=proofs)
                    got = (proofs[vrf] if vrf in proofs else
                           _read6(s, source, command.replace(" |", f" table {vrf}.inet6.0 |", 1), vrf))
                    rows6, why = ([], got) if isinstance(got, str) else _junos6(got, f"{vrf}.inet6.0", vrf)
                except BaseException:
                    s.close()
                    raise
                if not why:
                    s.close()
                else:
                    try:  # G8: as on ios
                        s.close()
                    except Exception as e:
                        why += f"; closing the session then failed: {type(e).__name__}: {e}".rstrip(".")
            if why:
                _m33(source.name, vrf, why)
            return _table([x for x in map(_route, rows + rows6) if x is not None], (4,) if why else (4, 6), why,
                          "device", source.name)
        elif source.platform in ("ios", "iosxe"):  # one table of both families (DESIGN.md 91.2 step 1b)
            s = ssh(source)
            try:  # a vrf: only a table the answer proves (DESIGN.md 90.48 4.4); IPv4 whole or not at all, first
                kept: dict[str, Output] = {}  # a vrf with IPv6 only: its IPv6 answer proved it (DESIGN.md 91.16, 1f-2)
                out = _read_vrf(s, source, f"{command} vrf {vrf}", vrf, proofs=kept) if vrf else s.show(command)
                rows = [] if vrf in kept else _route_rows(out)
                rows6, why = _ipv6_rows(kept[vrf], vrf) if vrf in kept else _ipv6(s, source, vrf)
            except BaseException:
                s.close()  # as a with block: an error of close() then goes up in place of the first
                raise
            if not why:
                s.close()
            else:
                try:  # G8: an error of close() after an IPv6 failure is added to the reason, never raised
                    s.close()
                except Exception as e:
                    why += f"; closing the session then failed: {type(e).__name__}: {e}".rstrip(".")
                _m33(source.name, vrf, why)
            return _table([x for x in map(_route, rows + rows6) if x is not None], (4,) if why else (4, 6), why,
                          "device", source.name)
        else:
            with ssh(source) as s:  # a vrf: only a table the answer proves (DESIGN.md 90.48 4.4)
                rows = _route_rows(_read_vrf(s, source, f"{command} vrf {vrf}", vrf) if vrf else s.show(command))
    if isinstance(source, Snapshot):  # 91.10 1f-10: the families of the snapshot; U15b or U9 when it has none
        families = source.families or (4,)
        return _table([x for x in map(_route, rows) if x is not None], families,
                      source.ipv6_unread if source.families else _no_ipv6(source.platform), "snapshot", source.device)
    # nxos, asa: nothing IPv6 is sent, no warning (DESIGN.md 91.2 1g-1, 1g-2, U9; junos since 91.10 1c-6)
    return _table([x for x in map(_route, rows) if x is not None], (4,), _no_ipv6(source.platform), "device",
                  source.name)


def vrfs(d: Device) -> list[str]:
    """The names of the VRFs of a device that have an IPv4 or an IPv6 table.

    In the order of the device's answer, as the device wrote them; never the global table, never a
    name that starts with __ (the device's own). On ios and iosxe, the VRFs whose protocols hold
    ipv4 or ipv6; on nxos, every VRF but default. On junos, the routing instances that have a table
    NAME.inet.0 or NAME.inet6.0, never master. ValueError when the device refused the read or its answer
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
    if d.platform == "junos":  # with a table NAME.inet.0 or NAME.inet6.0 (DESIGN.md 90.48 "Step 4c, 6.", 91.16 1f-1)
        try:
            info = junosxml.reply(out, "instance-information")
        except RuntimeError as e:  # the reason after "as asked: ", its quoted words without full stops at the end
            raise ValueError(f"{d.name} did not answer '{command}' with its list of routing instances: "
                             f"{_asked(e, out)}. On a device with no vrf, call snapshot(d) without vrfs.") from None
        cores = junosxml.kids(info, "instance-core")
        if "master" not in [junosxml.text(c, "instance-name") for c in cores]:  # Junos lists it (DECISION 57)
            raise ValueError(f"{d.name} did not answer '{command}' with its whole list of routing instances: the "
                             "answer holds no instance 'master', which Junos always lists, so it may have been cut "
                             "short. Read it again.")
        return list(dict.fromkeys(
            n for c in cores if (n := junosxml.text(c, "instance-name")) and n != "master" and not n.startswith("__")
            and any(junosxml.text(r, "irib-name") in (f"{n}.inet.0", f"{n}.inet6.0") for r in junosxml.kids(c, "instance-rib"))))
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
        names = [r["name"] for r in out.table() if {"ipv4", "ipv6"} & set(r["protocols"].split(","))]  # 91.16 1f-1
    return list(dict.fromkeys(n for n in names if not n.startswith("__")))
