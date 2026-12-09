"""Snapshot: routes, neighbours, interfaces and configuration of one device, read in one session.

Take one before a change and one after, then compare(before, after). With BOGO_REPLAY set,
the outputs come from saved files and nothing connects.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn

from bogolang import diag, junosxml, platforms
from bogolang.device import Config, ConfigDiff, Device, Output, Row, Session, _refusal, _route_rows, _slug, diff, ssh
from bogolang.net import IP
from bogolang.reach import Moment, now

__all__ = ["Snapshot", "SnapshotDiff", "snapshot", "compare", "load_snapshot", "VrfError"]

_FORMAT = "bogolang snapshot"
_VERSION = 1


class VrfError(ValueError, RuntimeError):
    """The table of a vrf that cannot be given safely: the device's answer does not prove it is the
    table of the vrf asked, or, on nxos, vrf="all" would mix every vrf in one table (DESIGN.md
    90.48). A ValueError, so a program that caught a ValueError still does. A RuntimeError too, so a
    program that caught the RuntimeError of 0.2.0 for a Junos routing instance that does not exist
    still does.

    device: the device name
    vrf: the vrf name asked"""

    def __init__(self, sentence: str, device: str, vrf: str) -> None:
        super().__init__(sentence)
        self.device = device
        self.vrf = vrf

    def __reduce__(self) -> tuple[object, ...]:
        # pickle and copy make it again without __init__, so a worker process can raise it (DESIGN.md 90.49)
        return (diag.remade, (type(self), self.args), diag.state(self))


# --- a vrf on a device (DESIGN.md 90.48 section 4) ------------------------------------------------

def _vrf_name(name: str) -> None:
    """The name rule (90.48 3.4): what can go into one command line. A value that is not a text
    keeps the TypeError of re.fullmatch, as in 0.2.0."""
    if not re.fullmatch(r"[\w.:-]+", name):
        raise ValueError(f"'{name}' is not a vrf name: use letters, digits, '_', '-', '.' or ':'.")


# the line that proves the table of a vrf, and how a sentence names it (90.48 4.4)
_PROOF = {"ios": (r"^\s*Routing\s+Table:\s*(\S+)\s*$", "'Routing Table: {}'"),
          "iosxe": (r"^\s*Routing\s+Table:\s*(\S+)\s*$", "'Routing Table: {}'"),
          "nxos": (r'^\s*IP\s+Route\s+Table\s+for\s+VRF\s+"([^"]*)"\s*$', "'IP Route Table for VRF \"{}\"'")}
_SHARED = (" Two vrf names share one saved file when they differ only by case or by signs other than a to z "
           "and 0 to 9.")
# the saved answers written in this run under BOGO_SAVE_REPLAY, by full path, and the vrf that wrote each (4.8)
_SAVED: dict[Path, str] = {}


def _first(text: str) -> str:
    """What the device said first: the first line that is not blank and not carets only, cut at 120
    characters (90.48 4.5 a), its full stops at the end removed first (DECISION 68) unless it is made of
    them only. "" when there is none."""
    for line in text.splitlines():
        x = line.strip()
        if x and set(x) != {"^"}:
            x = x.rstrip(".") or x
            return x if len(x) <= 120 else x[:120] + "..."
    return ""


def _saved(d: Device, command: str, vrf: str) -> None:
    """The warning when this read of a vrf replaces a saved answer another vrf name wrote in this run (4.8)."""
    save = os.environ.get("BOGO_SAVE_REPLAY")
    if not save or os.environ.get("BOGO_REPLAY"):  # under BOGO_REPLAY nothing is written
        return
    path = Path(save) / d.name / (_slug(command) + ".txt")
    other = _SAVED.get(path)
    if other is not None and other != vrf:
        print(f"warning: the saved answer {path} of the vrf '{vrf}' replaces the one of the vrf '{other}' written "
              "in this run: two vrf names share one saved file when they differ only by case or by signs other "
              f"than a to z and 0 to 9. Under --replay the vrf '{other}' "
              # on junos the shared file may prove both names (DECISION 61)
              f"{'may' if d.platform == 'junos' else 'will'} then be refused.", file=sys.stderr)
    _SAVED[path] = vrf


def _read_vrf(s: Session, d: Device, command: str, vrf: str, snap: bool = False) -> Output:
    """Read the table of a vrf on ios, iosxe or nxos; VrfError when the answer does not prove it is
    that table (90.48 4.4, 4.5). Never an empty table for a vrf the device did not show.
    snap: the read is part of snapshot(d, vrfs=[...]), which adds part d of 4.5."""
    out = s.show(command)
    _saved(d, command, vrf)
    pattern, shown = _PROOF[d.platform]
    names = [m[1] for line in out.text.splitlines() if (m := re.match(pattern, line))]
    other = next((n for n in names if n != vrf), None)
    refused = "" if names else _refusal(out.text, d.platform)
    if other is not None:
        sentence = (f"{d.name} did not answer '{command}' with the table of the vrf '{vrf}': the answer is the table "
                    f"of '{other}'. A vrf name is case-sensitive.")
    elif refused:  # part a0: the device refused the command; it did not say it has no such vrf (DECISION 67)
        sentence = f"{d.name} refused '{command}': {refused.rstrip('.')}. The table of the vrf '{vrf}' could not be read."
    elif not names:
        first = _first(out.text)
        sentence = (f"{d.name} has no vrf '{vrf}', or did not answer '{command}' with its table: the answer holds "
                    f"no line {shown.format(vrf)}. " + (f"It said: '{first}'." if first else "It said nothing.")
                    + " vrfs(d) lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive.")
        if d.platform in ("ios", "iosxe") and vrf in ("default", "global"):
            sentence += " The global table is read with routes(d), with no vrf."
        elif d.platform in ("ios", "iosxe") and vrf == "all":
            sentence += " vrfs(d) lists the vrfs; read each with its own name."
    else:
        return out
    _fail(d, command, vrf, sentence, snap, shared=other is not None, removed=other is None and not refused)


def _fail(d: Device, command: str, vrf: str, sentence: str, snap: bool, shared: bool, removed: bool) -> NoReturn:
    """Raise the VrfError of a vrf read with parts c and d of 90.48 4.5. shared: the sentence that two
    names share a saved file (after a' and J1). removed: the advice on a name typed wrong or a vrf removed
    since the list was made (90.49)."""
    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        sentence += f" Under --replay this answer is the saved file {Path(replay) / d.name / (_slug(command) + '.txt')}."
        if shared:
            sentence += _SHARED
    if snap:  # part d
        sentence += " snapshot() returned nothing."
        if removed and not replay:
            sentence += (" A name typed wrong, or a vrf removed since the list was made, is not read: take both"
                         " pictures with vrfs=vrfs(d).")
    raise VrfError(sentence, d.name, vrf)


def _read_junos(s: Session, d: Device, vrf: str, snap: bool = False) -> list[Row]:
    """The rows of the table NAME.inet.0 of a routing instance on junos; VrfError when the answer does not
    prove it is that table (DESIGN.md 90.48, "Step 4c, 5."). An answer that is not the XML asked keeps the
    RuntimeError of 0.2.0, in its words."""
    out = s.show((platforms.command(d, "routes") or "").replace(" |", f" table {vrf}.inet.0 |", 1))
    command, table = out.command, f"{vrf}.inet.0"
    _saved(d, command, vrf)
    root = junosxml.reply(out, "rpc-reply")  # today's checks, in their order and words (5.2.1)
    info = next((x for x in root.iter() if junosxml._local(x.tag) == "route-information"), None)
    error = next((x for x in root.iter() if junosxml._local(x.tag) == "route-table-error"), None)
    if info is None and error is None:
        junosxml.reply(out, "route-information")  # raises today's RuntimeError, word for word (5.2.4)
    if info is not None:
        # each name once, in the order of the answer; a table with no name is left out (5.3)
        names = list(dict.fromkeys(n for t in junosxml.kids(info, "route-table") if (n := junosxml.text(t, "table-name"))))
        if table in names:
            return junosxml.route_rows(out, table, vrf, snap)
        if names:  # J1
            held = f"the table '{names[0]}'" if len(names) == 1 else "the tables " + ", ".join(f"'{n}'" for n in names)
            sentence = (f"{d.name} did not answer '{command}' with the table of the routing instance '{vrf}': the "
                        f"answer holds {held} and no table '{table}'. A routing-instance name is case-sensitive in "
                        "Bogolang.")
            same = next((n for n in names if n.lower() == table.lower()), None)
            if same is not None:
                sentence += (f" Junos matched the name in other letters: the instance is '{same[:-7]}'. To read it, "
                             f'write routes(d, vrf="{same[:-7]}").')
            _fail(d, command, vrf, sentence, snap, shared=True, removed=False)
        sentence = (f"{d.name} answered '{command}' with no table '{table}' and no error: the routing instance "  # J2
                    f"'{vrf}' may exist with no IPv4 table, or with one that holds no route now. vrfs(d) lists the "
                    "routing instances that have one.")
    else:  # J3
        said = junosxml.deep(error, "route-table-error-str") if error is not None else ""
        said = said.rstrip(".") or said  # as _first: a text of full stops only is kept
        sentence = (f"{d.name} has no routing instance '{vrf}' with an IPv4 table, or did not answer '{command}' "
                    "with its table: the answer is an error, not a table. "
                    + (f"It said: '{said}'." if said else "It said nothing.")
                    + " vrfs(d) lists the routing instances that have an IPv4 table.")
    if vrf in ("master", "default", "global"):  # J-b (DECISION 56)
        sentence += " The global table is read with routes(d), with no vrf."
    _fail(d, command, vrf, sentence, snap, shared=False, removed=True)


class Snapshot:
    """The state of one device at one time, from snapshot() or load_snapshot(). Give two to compare().

    device, platform: the device name and its platform
    taken: when the snapshot was taken, as a Moment
    routes, neighbors, interfaces: the parsed tables, as rows (neighbours from CDP, LLDP on Junos);
    routes is the global table
    vrf_routes: the table of each vrf read with snapshot(d, vrfs=[...]), by name, in the order read
    vrfs: the names of the vrfs read (read-only)
    config: the running configuration, as a Config"""

    def __init__(self, device: str, platform: str, taken: Moment, routes: list[Row], neighbors: list[Row],
                 interfaces: list[Row], config: Config, vrf_routes: dict[str, list[Row]] | None = None) -> None:
        self.device = device
        self.platform = platform
        self.taken = taken
        self.routes = routes
        self.neighbors = neighbors
        self.interfaces = interfaces
        self.config = config
        self.vrf_routes: dict[str, list[Row]] = {} if vrf_routes is None else vrf_routes

    @property
    def vrfs(self) -> list[str]:
        """The names of the vrfs read, in the order read. [] when none was read."""
        return list(self.vrf_routes)

    def _data(self) -> dict[str, object]:
        data: dict[str, object] = {
            "format": _FORMAT, "version": 2 if self.vrf_routes else _VERSION,  # 2 only with vrfs (90.48 9.1)
            "device": self.device, "ip": str(self.config.device.ip), "platform": self.platform,
            "taken": self.taken.to_python().isoformat(),
            "routes": [_plain(r) for r in self.routes],
        }
        if self.vrf_routes:
            data["vrfs"] = {n: [_plain(r) for r in rows] for n, rows in self.vrf_routes.items()}
        data.update({
            "neighbors": [_plain(r) for r in self.neighbors],
            "interfaces": [_plain(r) for r in self.interfaces],
            "config": self.config.text, "config_taken": self.config.taken,
        })
        return data

    def save(self, path: str) -> None:
        """Write it to a JSON file that load_snapshot() reads back. ValueError, and nothing written, when a
        vrf name is not one the loader reads."""
        for name in self.vrf_routes:
            try:
                _vrf_name(name)
            except ValueError as e:
                raise ValueError(f"save: {e} Nothing was written.") from None
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self._data(), f, indent=1, ensure_ascii=False)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Snapshot) and self._data() == other._data()

    __hash__ = None  # type: ignore[assignment]  # mutable lists inside

    def __repr__(self) -> str:
        return (f"Snapshot({self.device}, {self.platform}, taken {self.taken}: {len(self.routes)} routes, "
                f"{len(self.neighbors)} neighbours, {len(self.interfaces)} interfaces, "
                f"{len(self.config.lines)} config lines"
                + (f", {len(self.vrf_routes)} vrf{'' if len(self.vrf_routes) == 1 else 's'}" if self.vrf_routes else "")
                + ")")


def _plain(r: Row) -> dict[str, str]:
    return {c: r[c] for c in r.columns}


def snapshot(d: Device, vrfs: list[str] = []) -> Snapshot:
    """The commands come from the platform table. A thing the platform has not (routes on AireOS,
    neighbours on an ASA) is an empty list. The routes are those of the global table.
    vrfs names vrfs whose tables are read too, on ios, iosxe, nxos and junos; snapshot(d, vrfs=vrfs(d)) reads
    them all. All or nothing: a vrf whose table the device does not prove is a VrfError, a routing table
    that cannot be read whole is a ValueError, and no snapshot is returned."""
    platforms.need(d, "interfaces", "snapshot()")
    platforms.need(d, "config", "snapshot()")
    # DESIGN.md 90.48 6.1: the kinds, then the platform, then each name, then the nxos names; nothing sent before
    if not isinstance(vrfs, (list, tuple)):
        raise TypeError(f'snapshot: vrfs takes a list of vrf names, such as vrfs=["BLUE"], not {type(vrfs).__name__}.')
    for name in vrfs:
        if not isinstance(name, str):
            raise TypeError(f"snapshot: a vrf name is a text, not {type(name).__name__}.")
    if vrfs:
        platforms.need(d, "vrfs", "snapshot() with vrfs")
    for name in vrfs:
        _vrf_name(name)
    if d.platform == "nxos":
        name = next((n for n in vrfs if n in ("default", "all")), "")
        if name == "default":
            raise ValueError("snapshot: on nxos the vrf 'default' is the global table, which every snapshot already "
                             "holds. Leave it out of vrfs.")
        if name == "all":
            raise ValueError(f"snapshot: on nxos ({d.name}) the vrf 'all' asks for the routes of every vrf in one "
                             "answer. A snapshot keeps one table per vrf. Name the vrfs, or use vrfs=vrfs(d).")
    if d.platform == "junos" and "master" in vrfs:  # DECISION 62
        raise ValueError("snapshot: on junos the routing instance 'master' holds the global table, inet.0, which every "
                         "snapshot already holds. Leave it out of vrfs.")
    taken = now()
    with ssh(d) as s:
        def read(thing: str) -> list[Row]:
            command = platforms.command(d, thing)
            return s.show(command).table() if command else []
        vrf_routes: dict[str, list[Row]] = {}
        junos = d.platform == "junos"  # its XML answers (DESIGN.md 30.3); LLDP, as Junos has no CDP
        routes = (junosxml.route_rows(s.show(platforms.command(d, "routes") or ""), "inet.0", snap=True) if junos else
                  _route_rows(s.show(cmd), snap=True) if (cmd := platforms.command(d, "routes")) else [])
        for name in dict.fromkeys(vrfs):  # each once, in the order given; the vrf column written here
            rows = (_read_junos(s, d, name, snap=True) if junos else
                    _route_rows(_read_vrf(s, d, f"{platforms.command(d, 'routes')} vrf {name}", name, snap=True),
                                snap=True))
            vrf_routes[name] = [Row({**_plain(r), "vrf": name}) for r in rows if _get(r, "network")]
        if junos:
            neighbors = junosxml.lldp_rows(s.show(platforms.command(d, "lldp") or ""))
            interfaces = junosxml.interface_rows(s.show(platforms.command(d, "interfaces") or ""))
        else:
            neighbors, interfaces = read("cdp"), read("interfaces")
        # the same Config that backup() builds, from this session
        config = Config(d, s.show(platforms.command(d, "config") or "").text, _utc_iso(taken))
    return Snapshot(d.name, d.platform, taken, routes, neighbors, interfaces, config, vrf_routes)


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
    if j.get("version") not in (1, 2):
        raise ValueError(f"{path} is a snapshot of version {j.get('version')!r}; this Bogolang reads versions 1 and 2.")
    try:
        d = Device(name=_text(j, "device"), ip=IP(_text(j, "ip")), platform=_text(j, "platform"))
        taken = Moment(datetime.fromisoformat(_text(j, "taken")))
        return Snapshot(d.name, d.platform, taken, _rows(j, "routes"), _rows(j, "neighbors"), _rows(j, "interfaces"),
                        Config(d, _text(j, "config"), _text(j, "config_taken")), _vrf_tables(j))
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


def _vrf_tables(j: dict[str, object]) -> dict[str, list[Row]]:
    """The "vrfs" of a file: none in version 1, a table by vrf name in version 2 (90.48 9.2, 9.3)."""
    v = j.get("vrfs")
    if j.get("version") == 1:
        if "vrfs" in j:
            raise ValueError("a file of version 1 holds no 'vrfs'.")
        return {}
    if not isinstance(v, dict) or not v or not all(
            isinstance(t, list) and all(isinstance(r, dict) for r in t) for t in v.values()):
        raise ValueError("'vrfs' is missing, empty, or is not a set of tables by vrf name.")
    for name in v:
        try:
            _vrf_name(name)
        except ValueError:
            raise ValueError(f"'{name}' is not a vrf name.") from None
    return {name: [Row(r) for r in t] for name, t in v.items()}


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
    """What compare(before, after) found. bool(d) is True when anything differs, or when a vrf was read
    by one snapshot only; print() shows + - ~ lines.

    routes_added, routes_removed, neighbors_added, neighbors_removed, interfaces_added,
    interfaces_removed: the rows only in after, or only in before
    interfaces_changed: (before, after) pairs of an interface whose address, status or protocol changed
    config: the ConfigDiff of the two configurations
    vrfs_only_before, vrfs_only_after: the vrfs read by one snapshot only, whose routes are not compared"""

    def __init__(self, routes_added: list[Row], routes_removed: list[Row], neighbors_added: list[Row],
                 neighbors_removed: list[Row], interfaces_added: list[Row], interfaces_removed: list[Row],
                 interfaces_changed: list[tuple[Row, Row]], config: ConfigDiff,
                 vrfs_only_before: list[str] | None = None, vrfs_only_after: list[str] | None = None) -> None:
        self.routes_added = routes_added
        self.routes_removed = routes_removed
        self.neighbors_added = neighbors_added
        self.neighbors_removed = neighbors_removed
        self.interfaces_added = interfaces_added
        self.interfaces_removed = interfaces_removed
        self.interfaces_changed = interfaces_changed
        self.config = config
        self.vrfs_only_before: list[str] = vrfs_only_before or []
        self.vrfs_only_after: list[str] = vrfs_only_after or []

    def __bool__(self) -> bool:
        return bool(self.routes_added or self.routes_removed or self.neighbors_added or self.neighbors_removed
                    or self.interfaces_added or self.interfaces_removed or self.interfaces_changed or self.config
                    or self.vrfs_only_before or self.vrfs_only_after)

    def __str__(self) -> str:
        out: list[str] = []

        def section(title: str, lines: list[str]) -> None:
            if lines:
                out.extend([title, *(f"  {x}" for x in lines)])

        section("Routes", [f"+ {_route_text(r)}" for r in self.routes_added]
                + [f"- {_route_text(r)}" for r in self.routes_removed])
        section("VRFs", [f"{n}: read before only, its routes are not compared" for n in self.vrfs_only_before]
                + [f"{n}: read after only, its routes are not compared" for n in self.vrfs_only_after])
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
    def named(name: str, rows: list[Row]) -> list[Row]:  # a vrf row is named by its table, never by its own column
        return [r if _get(r, "vrf") == name else Row({**_plain(r), "vrf": name}) for r in rows]

    for name in a.vrf_routes:  # each vrf read by both, after the global table (90.48 8.3)
        if name in b.vrf_routes:
            added, removed = _split(named(name, a.vrf_routes[name]), named(name, b.vrf_routes[name]), _route_key)
            ra, rr = ra + added, rr + removed
    na, nr = _split(a.neighbors, b.neighbors, _neighbor_key)
    ia, ir = _split(a.interfaces, b.interfaces, _interface_key)
    before = {_interface_key(r): r for r in a.interfaces}
    changed = [(before[_interface_key(r)], r) for r in b.interfaces
               if _interface_key(r) in before and _interface_state(before[_interface_key(r)]) != _interface_state(r)]
    return SnapshotDiff(ra, rr, na, nr, ia, ir, changed, diff(a.config, b.config),
                        [n for n in a.vrf_routes if n not in b.vrf_routes], [n for n in b.vrf_routes if n not in a.vrf_routes])
