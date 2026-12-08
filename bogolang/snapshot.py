"""Snapshot: routes, neighbours, interfaces and configuration of one device, read in one session.

Take one before a change and one after, then compare(before, after). With BOGO_REPLAY set,
the outputs come from saved files and nothing connects.
"""
from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable
from datetime import datetime, timezone

from bogolang import junosxml, platforms
from bogolang.device import Config, ConfigDiff, Device, Row, diff, ssh
from bogolang.net import IP
from bogolang.reach import Moment, now

__all__ = ["Snapshot", "SnapshotDiff", "snapshot", "compare", "load_snapshot"]

_FORMAT = "bogolang snapshot"
_VERSION = 1


class Snapshot:
    """The state of one device at one time, from snapshot() or load_snapshot(). Give two to compare().

    device, platform: the device name and its platform
    taken: when the snapshot was taken, as a Moment
    routes, neighbors, interfaces: the parsed tables, as rows (neighbours from CDP, LLDP on Junos)
    config: the running configuration, as a Config"""

    def __init__(self, device: str, platform: str, taken: Moment, routes: list[Row], neighbors: list[Row],
                 interfaces: list[Row], config: Config) -> None:
        self.device = device
        self.platform = platform
        self.taken = taken
        self.routes = routes
        self.neighbors = neighbors
        self.interfaces = interfaces
        self.config = config

    def _data(self) -> dict[str, object]:
        return {
            "format": _FORMAT, "version": _VERSION,
            "device": self.device, "ip": str(self.config.device.ip), "platform": self.platform,
            "taken": self.taken.to_python().isoformat(),
            "routes": [_plain(r) for r in self.routes],
            "neighbors": [_plain(r) for r in self.neighbors],
            "interfaces": [_plain(r) for r in self.interfaces],
            "config": self.config.text, "config_taken": self.config.taken,
        }

    def save(self, path: str) -> None:
        """Write it to a JSON file that load_snapshot() reads back."""
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self._data(), f, indent=1, ensure_ascii=False)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Snapshot) and self._data() == other._data()

    __hash__ = None  # type: ignore[assignment]  # mutable lists inside

    def __repr__(self) -> str:
        return (f"Snapshot({self.device}, {self.platform}, taken {self.taken}: {len(self.routes)} routes, "
                f"{len(self.neighbors)} neighbours, {len(self.interfaces)} interfaces, "
                f"{len(self.config.lines)} config lines)")


def _plain(r: Row) -> dict[str, str]:
    return {c: r[c] for c in r.columns}


def snapshot(d: Device) -> Snapshot:
    """The commands come from the platform table. A thing the platform has not (routes on AireOS,
    neighbours on an ASA) is an empty list."""
    platforms.need(d, "interfaces", "snapshot()")
    platforms.need(d, "config", "snapshot()")
    taken = now()
    with ssh(d) as s:
        def read(thing: str) -> list[Row]:
            command = platforms.command(d, thing)
            return s.show(command).table() if command else []
        if d.platform == "junos":  # its XML answers (DESIGN.md 30.3); LLDP, as Junos has no CDP
            routes = junosxml.route_rows(s.show(platforms.command(d, "routes") or ""), "inet.0")
            neighbors = junosxml.lldp_rows(s.show(platforms.command(d, "lldp") or ""))
            interfaces = junosxml.interface_rows(s.show(platforms.command(d, "interfaces") or ""))
        else:
            routes, neighbors, interfaces = read("routes"), read("cdp"), read("interfaces")
        # the same Config that backup() builds, from this session
        config = Config(d, s.show(platforms.command(d, "config") or "").text, _utc_iso(taken))
    return Snapshot(d.name, d.platform, taken, routes, neighbors, interfaces, config)


def _utc_iso(m: Moment) -> str:
    return m.to_python().astimezone(timezone.utc).isoformat(timespec="seconds")


def load_snapshot(path: str) -> Snapshot:
    """A snapshot saved with .save(path). Contacts no device. ValueError when the file is not a
    snapshot, is damaged, or was written by another snapshot version."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        j = json.loads(text)
    except ValueError as e:
        raise ValueError(f"{path} is not a snapshot file: it is not valid JSON ({e}).") from None
    if not isinstance(j, dict) or j.get("format") != _FORMAT:
        raise ValueError(f"{path} is not a snapshot file: it has no '{_FORMAT}' format mark.")
    if j.get("version") != _VERSION:
        raise ValueError(f"{path} is a snapshot of version {j.get('version')!r}; this Bogolang reads version {_VERSION}.")
    try:
        d = Device(name=_text(j, "device"), ip=IP(_text(j, "ip")), platform=_text(j, "platform"))
        taken = Moment(datetime.fromisoformat(_text(j, "taken")))
        return Snapshot(d.name, d.platform, taken, _rows(j, "routes"), _rows(j, "neighbors"), _rows(j, "interfaces"),
                        Config(d, _text(j, "config"), _text(j, "config_taken")))
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"{path} is a damaged snapshot file: {e}") from None


def _text(j: dict[str, object], key: str) -> str:
    v = j.get(key)
    if not isinstance(v, str):
        raise ValueError(f"'{key}' is missing or is not text.")
    return v


def _rows(j: dict[str, object], key: str) -> list[Row]:
    v = j.get(key)
    if not isinstance(v, list) or not all(isinstance(r, dict) for r in v):
        raise ValueError(f"'{key}' is missing or is not a list of rows.")
    return [Row(r) for r in v]


# --- compare ---------------------------------------------------------------------------------

def _get(r: Row, *names: str) -> str:
    """The first of these columns the row has. IOS and ASA name some route columns differently."""
    for n in names:
        if n in r.columns:
            return r[n]
    return ""


def _prefix_len(r: Row) -> str:
    plen = _get(r, "prefix_length")
    mask = _get(r, "netmask")
    if not plen and mask:
        try:
            return str(ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen)
        except ValueError:
            return mask
    return plen


def _route_key(r: Row) -> tuple[str, ...]:
    return (_get(r, "vrf"), _get(r, "protocol"), _get(r, "network"), _prefix_len(r),
            _get(r, "nexthop_ip", "nexthopip"), _get(r, "nexthop_if", "nexthopif"))


def _neighbor_key(r: Row) -> tuple[str, ...]:
    return (_get(r, "neighbor_name", "chassis_id"), _get(r, "local_interface"), _get(r, "neighbor_interface"))


def _interface_key(r: Row) -> tuple[str, ...]:
    return (_get(r, "interface", "name"),)  # AireOS calls the column name


def _interface_state(r: Row) -> tuple[str, ...]:
    return (_get(r, "ip_address"), _get(r, "status"), _get(r, "proto"))


def _split(a: list[Row], b: list[Row], key: Callable[[Row], tuple[str, ...]]) -> tuple[list[Row], list[Row]]:
    """Added (in b, not in a) and removed (in a, not in b)."""
    ka, kb = {key(r) for r in a}, {key(r) for r in b}
    return [r for r in b if key(r) not in ka], [r for r in a if key(r) not in kb]


class SnapshotDiff:
    """What compare(before, after) found. bool(d) is True when anything differs; print() shows + - ~ lines.

    routes_added, routes_removed, neighbors_added, neighbors_removed, interfaces_added,
    interfaces_removed: the rows only in after, or only in before
    interfaces_changed: (before, after) pairs of an interface whose address, status or protocol changed
    config: the ConfigDiff of the two configurations"""

    def __init__(self, routes_added: list[Row], routes_removed: list[Row], neighbors_added: list[Row],
                 neighbors_removed: list[Row], interfaces_added: list[Row], interfaces_removed: list[Row],
                 interfaces_changed: list[tuple[Row, Row]], config: ConfigDiff) -> None:
        self.routes_added = routes_added
        self.routes_removed = routes_removed
        self.neighbors_added = neighbors_added
        self.neighbors_removed = neighbors_removed
        self.interfaces_added = interfaces_added
        self.interfaces_removed = interfaces_removed
        self.interfaces_changed = interfaces_changed
        self.config = config

    def __bool__(self) -> bool:
        return bool(self.routes_added or self.routes_removed or self.neighbors_added or self.neighbors_removed
                    or self.interfaces_added or self.interfaces_removed or self.interfaces_changed or self.config)

    def __str__(self) -> str:
        out: list[str] = []

        def section(title: str, lines: list[str]) -> None:
            if lines:
                out.extend([title, *(f"  {x}" for x in lines)])

        section("Routes", [f"+ {_route_text(r)}" for r in self.routes_added]
                + [f"- {_route_text(r)}" for r in self.routes_removed])
        section("Neighbours", [f"+ {_neighbor_text(r)}" for r in self.neighbors_added]
                + [f"- {_neighbor_text(r)}" for r in self.neighbors_removed])
        section("Interfaces", [f"+ {_interface_text(r)}" for r in self.interfaces_added]
                + [f"- {_interface_text(r)}" for r in self.interfaces_removed]
                + [f"~ {_interface_key(a)[0]}: {_state_text(a)}, now {_state_text(b)}" for a, b in self.interfaces_changed])
        section("Configuration", str(self.config).splitlines() if self.config else [])
        return "\n".join(out) or "No difference."

    def __repr__(self) -> str:
        return f"SnapshotDiff({'changes' if self else 'no difference'})"


def _route_text(r: Row) -> str:
    vrf, proto, net, plen, hop, port = _route_key(r)
    via = " via " + ", ".join(x for x in (hop, port) if x) if hop or port else ""
    return f"{proto} {net}/{plen}{via}" + (f" (vrf {vrf})" if vrf else "")


def _neighbor_text(r: Row) -> str:
    name, local, remote = _neighbor_key(r)
    return f"{name} on {local}, its port {remote}"


def _state_text(r: Row) -> str:
    ip, status, proto = _interface_state(r)
    return f"{ip} {status}/{proto}"


def _interface_text(r: Row) -> str:
    return f"{_interface_key(r)[0]} {_state_text(r)}"


def compare(a: Snapshot, b: Snapshot) -> SnapshotDiff:
    """a is before, b is after. Uptimes, hold times and metrics are not compared."""
    if a.device != b.device:
        raise ValueError(f"These snapshots are of two devices, {a.device} and {b.device}. "
                         "Compare two snapshots of the same device.")
    ra, rr = _split(a.routes, b.routes, _route_key)
    na, nr = _split(a.neighbors, b.neighbors, _neighbor_key)
    ia, ir = _split(a.interfaces, b.interfaces, _interface_key)
    before = {_interface_key(r): r for r in a.interfaces}
    changed = [(before[_interface_key(r)], r) for r in b.interfaces
               if _interface_key(r) in before and _interface_state(before[_interface_key(r)]) != _interface_state(r)]
    return SnapshotDiff(ra, rr, na, nr, ia, ir, changed, diff(a.config, b.config))
