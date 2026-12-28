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
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn, overload

from bogolang import diag, junosxml, platforms
from bogolang.device import (Config, ConfigDiff, Device, Output, Row, Session, _interface_rows, _ipv6_interface_rows,
                             _V6_HEAD, _V6_LOG, _interface_id, _ipv6_rows, _m9, _one_end, _refusal, _route_rows, _slug, diff,
                             ssh)
from bogolang.net import IP, IfAddr
from bogolang.reach import Moment, now
from bogolang.topology import Topology, TopologyDiff, _addresses, _compare, _whole_addresses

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


_GLOBAL = {"ios": ("default", "global", "all"), "iosxe": ("default", "global", "all"),
           "junos": ("master", "default", "global")}  # never sent the IPv6 proof (DESIGN.md 91.16, 1f-15, D78)
_GONE4 = re.compile(r"% IP routing table vrf (\S+) does not exist", re.ASCII)  # the IPv4 sentence of 1f-2


def _asked(e: RuntimeError, out: Output) -> str:
    """The words of junosxml.reply after "as asked: ", with no full stop at the end (90.48, "Step 4c, 6.")."""
    why = str(e)[len(f"{out.device.name} did not answer '{out.command}' as asked: "):].removesuffix(".")
    if m := re.fullmatch(r"it said '(.*)'", why, re.DOTALL):
        why = f"it said '{m[1].rstrip('.')}'"
    return why


def _u13(out: Output, info: ET.Element | None, names: list[str], error: ET.Element | None) -> str:
    """U13's {why} (DESIGN.md 91.10 section 8): what a vrf's Junos answer holds in place of its table."""
    if info is not None and names:  # J1's two forms
        return (f"it holds the table '{names[0]}'" if len(names) == 1
                else "it holds the tables " + ", ".join(f"'{n}'" for n in names))
    if info is not None and error is None:  # the J2 form
        return "it holds no table"
    if error is not None:  # the J3 form; an empty text in the words of the IPv4 sentence (91.11 R8)
        said = junosxml.deep(error, "route-table-error-str")
        return f"it says '{said.rstrip('.') or said}'" if said else "it said nothing"
    try:  # not the XML asked: reply raises, as the answer has no route-information
        junosxml.reply(out, "route-information")
    except RuntimeError as e:
        return _asked(e, out)
    return ""


def _prove6(s: Session, d: Device, command6: str, vrf: str) -> tuple[Output | None, str, str]:
    """Send the IPv6 command that may prove a vrf with no IPv4 table (DESIGN.md 91.16, 1f-15 to 1f-18): (its answer,
    "", "") when the answer holds the table of vrf named exactly as asked; else (None, M34, the name of the Junos
    instance the answer holds in other letters, or ""). An Exception of the read is M34, never raised."""
    replay = os.environ.get("BOGO_REPLAY")
    path = Path(replay or ".") / d.name / (_slug(command6) + ".txt")
    tail, same = "", ""
    if replay and not path.exists():  # 1b-8: not sent, no record row
        why = f"there is no saved answer for it under --replay (the file needed is {path})"
    else:
        if replay:
            tail = f"; under --replay it is the saved file {path}"
        try:
            if replay:  # 91.7 ruling B12: a folder, or a file that cannot be opened, is a failed read
                open(path, "rb").close()
            out = s._read(command6, warn=False)
        except Exception as e:  # KeyboardInterrupt and the other BaseExceptions go through
            why = f"reading it failed: {type(e).__name__}: {e}".rstrip(".")
        else:
            _saved(d, command6, vrf)
            why, same = _why6(out, vrf)
            if not why:
                return out, "", ""
    lead = (f"hold the table '{vrf}.inet6.0'" if d.platform == "junos" else f"prove an IPv6 table of the vrf '{vrf}'")
    return None, f" Nor does the answer to '{command6}' {lead}: {why}{tail}.", same


def _why6(out: Output, vrf: str) -> tuple[str, str]:
    """Why an IPv6 answer does not prove vrf, or "" when it does (1f-16), and on junos the instance it names in other
    letters. ios, iosxe: the first V3 line names vrf exactly; its log lines out, with M9 each when it proves nothing."""
    d = out.device
    if d.platform == "junos":
        table = f"{vrf}.inet6.0"
        try:
            root = junosxml.reply(out, "rpc-reply")
        except RuntimeError as e:
            return _asked(e, out), ""
        info = next((x for x in root.iter() if junosxml._local(x.tag) == "route-information"), None)
        names = list(dict.fromkeys(n for t in (junosxml.kids(info, "route-table") if info is not None else [])
                                   if (n := junosxml.text(t, "table-name"))))
        if table in names:
            return "", ""
        error = next((x for x in root.iter() if junosxml._local(x.tag) == "route-table-error"), None)
        same = next((n[:-8] for n in names if n.lower() == table.lower()), "")
        return _u13(out, info, names, error), same
    lines = _one_end(out.text).splitlines()  # the line numbers of the reader of 1b (91.5 R7, R8)
    kept = "\n".join(x for x in lines if not _V6_LOG.match(x))
    head = next((m for x in kept.splitlines() if (m := _V6_HEAD.match(x))), None)
    if head is not None and head[1] == vrf and not _refusal(kept, d.platform):
        return "", ""  # the reader of 1b prints the M9 lines when it reads the answer
    for k, x in enumerate(lines, 1):
        if _V6_LOG.match(x):
            _m9(d, out.command, k, x)
    if head is not None and not _refusal(kept, d.platform):
        return f"its first header names the vrf '{head[1]}'", ""
    first = _first(kept)
    return (f"it said '{first}'" if first else "it was empty"), ""


def _read_vrf(s: Session, d: Device, command: str, vrf: str, snap: bool = False,
              proofs: dict[str, Output] | None = None) -> Output:
    """Read the table of a vrf on ios, iosxe or nxos; VrfError when the answer does not prove it is
    that table (90.48 4.4, 4.5). Never an empty table for a vrf the device did not show.
    snap: the read is part of snapshot(d, vrfs=[...]), which adds part d of 4.5.
    proofs: on ios and iosxe, where the answer of a vrf with IPv6 only is kept; such a vrf has no IPv4 table, and the
    IPv4 answer returned is not read (DESIGN.md 91.16, 1f-2)."""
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
                    + (" vrfs(d) lists the vrfs of a device that have an IPv4 table; a vrf name is case-sensitive."
                       if d.platform == "nxos" else  # M38, not on nxos (DESIGN.md 91.16, D75)
                       " vrfs(d) lists the vrfs of a device that have an IPv4 or an IPv6 table; a vrf name is "
                       "case-sensitive."))
        if d.platform in ("ios", "iosxe") and vrf in _GLOBAL[d.platform]:  # R-FB11: these never get the proof
            sentence += (" vrfs(d) lists the vrfs; read each with its own name." if vrf == "all" else
                         " The global table is read with routes(d), with no vrf.")
        elif proofs is not None and d.platform in ("ios", "iosxe") and _gone4(out.text, vrf):  # 1f-2 step 2
            out6, after, _ = _prove6(s, d, f"show ipv6 route vrf {vrf}", vrf)
            if out6 is not None:
                proofs[vrf] = out6
                return out
            _fail(d, command, vrf, sentence, snap, shared=False, removed=True, after=after)
    else:
        return out
    _fail(d, command, vrf, sentence, snap, shared=other is not None, removed=other is None and not refused)


def _gone4(text: str, vrf: str) -> bool:
    """The IPv4 answer is, blank lines and log lines apart, exactly the line '% IP routing table vrf X does not exist'
    with X as asked, compared as V15 compares its line (DESIGN.md 91.16, 1f-2; no M9 for its log lines)."""
    said = [x.strip() for x in text.splitlines() if x.strip() and not _V6_LOG.match(x)]
    return len(said) == 1 and (m := _GONE4.fullmatch(said[0])) is not None and m[1] == vrf


def _fail(d: Device, command: str, vrf: str, sentence: str, snap: bool, shared: bool, removed: bool,
          after: str = "") -> NoReturn:
    """Raise the VrfError of a vrf read with parts c and d of 90.48 4.5. shared: the sentence that two
    names share a saved file (after a' and J1). removed: the advice on a name typed wrong or a vrf removed
    since the list was made (90.49). after: M34 and the J1 hint of a failed IPv6 proof, after the replay tail
    (DESIGN.md 91.16, 2.6)."""
    replay = os.environ.get("BOGO_REPLAY")
    if replay:
        sentence += f" Under --replay this answer is the saved file {Path(replay) / d.name / (_slug(command) + '.txt')}."
    sentence += after
    if replay and shared:
        sentence += _SHARED
    if snap:  # part d
        sentence += " snapshot() returned nothing."
        if removed and not replay:
            sentence += (" A name typed wrong, or a vrf removed since the list was made, is not read: take both"
                         " pictures with vrfs=vrfs(d).")
    raise VrfError(sentence, d.name, vrf)


def _read_junos(s: Session, d: Device, vrf: str, snap: bool = False, proofs: dict[str, Output] | None = None) -> list[Row]:
    """The rows of the table NAME.inet.0 of a routing instance on junos; VrfError when the answer does not
    prove it is that table (DESIGN.md 90.48, "Step 4c, 5."). An answer that is not the XML asked keeps the
    RuntimeError of 0.2.0, in its words. proofs: where the answer of NAME.inet6.0 is kept when it proves an
    instance with IPv6 only, which gives no IPv4 row (DESIGN.md 91.16, 1f-3)."""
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
                    "routing instances that have an IPv4 or an IPv6 table.")  # M38
        if proofs is not None and error is None and vrf not in _GLOBAL[d.platform]:  # 1f-3 step 2
            out6, after, same = _prove6(s, d, (platforms.command(d, "routes") or "").replace(
                " |", f" table {vrf}.inet6.0 |", 1), vrf)
            if out6 is not None:
                proofs[vrf] = out6
                return []
            if same:  # the J1 hint after M34; then no advice on a name typed wrong (1f-3 step 4)
                after += (f" Junos matched the name in other letters: the instance is '{same}'. To read it, write "
                          f'routes(d, vrf="{same}").')
            _fail(d, command, vrf, sentence, snap, shared=bool(same), removed=not same, after=after)
    else:  # J3
        said = junosxml.deep(error, "route-table-error-str") if error is not None else ""
        said = said.rstrip(".") or said  # as _first: a text of full stops only is kept
        sentence = (f"{d.name} has no routing instance '{vrf}' with an IPv4 table, or did not answer '{command}' "
                    "with its table: the answer is an error, not a table. "
                    + (f"It said: '{said}'." if said else "It said nothing.")
                    + " vrfs(d) lists the routing instances that have an IPv4 or an IPv6 table.")  # M38
    if vrf in _GLOBAL[d.platform]:  # J-b (DECISION 56)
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
    config: the running configuration, as a Config
    families: (4, 6) when the IPv6 part was read whole, (4,) when it was not; None for a snapshot of a platform
    with no IPv6 reader (nxos, asa, aireos), from a file of version 1 or 2, or built without it
    ipv6_unread: why the IPv6 part is not there, with families (4,); else \"\""""

    # the defaults of a snapshot built without them, and of one pickled by version 0.3.0 (DESIGN.md 91.10 G13)
    families: tuple[int, ...] | None = None
    ipv6_unread = ""

    def __init__(self, device: str, platform: str, taken: Moment, routes: list[Row], neighbors: list[Row],
                 interfaces: list[Row], config: Config, vrf_routes: dict[str, list[Row]] | None = None, *,
                 families: tuple[int, ...] | None = None, ipv6_unread: str = "") -> None:
        # 91.10 1f-4: M40, M39, M41, in this order; members of type int only (91.7 ruling B16)
        if families not in (None, (4,), (4, 6)) or any(type(f) is not int for f in families or ()):
            raise ValueError(f"Snapshot: families is None, (4,) or (4, 6), not {families!r}.")
        if not isinstance(ipv6_unread, str):  # M42, after M40 (2026-12-14 ruling R6)
            raise ValueError(f"Snapshot: ipv6_unread is a text, the reason the IPv6 part is not there, not "
                             f"{type(ipv6_unread).__name__}.")
        if families == (4,) and not ipv6_unread:
            raise ValueError("Snapshot: families=(4,) needs ipv6_unread, the reason the IPv6 part is not there. "
                             "Give it, or leave families out.")
        if families != (4,) and ipv6_unread:
            raise ValueError(f"Snapshot: ipv6_unread is given only with families=(4,), not with families={families!r}.")
        self.device = device
        self.platform = platform
        self.taken = taken
        self.routes = routes
        self.neighbors = neighbors
        self.interfaces = interfaces
        self.config = config
        self.vrf_routes: dict[str, list[Row]] = {} if vrf_routes is None else vrf_routes
        if families is not None:
            self.families = families
        if ipv6_unread:
            self.ipv6_unread = ipv6_unread

    @property
    def vrfs(self) -> list[str]:
        """The names of the vrfs read, in the order read. [] when none was read."""
        return list(self.vrf_routes)

    def _data(self) -> dict[str, object]:
        # 91.10 1f-8: version 3 when families is set, by content only; else 2 only with vrfs (90.48 9.1), byte for byte
        data: dict[str, object] = {
            "format": _FORMAT, "version": 3 if self.families is not None else 2 if self.vrf_routes else _VERSION,
            "device": self.device, "ip": str(self.config.device.ip), "platform": self.platform,
        }
        if self.families is not None:
            data["families"] = list(self.families)
            if self.families == (4,):
                data["ipv6_unread"] = self.ipv6_unread
        data.update({
            "taken": self.taken.to_python().isoformat(),
            "routes": [_plain(r) for r in self.routes],
        })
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
    them all. All or nothing: a vrf whose table the device does not prove is a VrfError, a routing table,
    a list of interfaces or a list of neighbours that cannot be read whole is a ValueError, and no
    snapshot is returned.
    On ios, iosxe and junos the IPv6 side is read after the rest, as one whole: the IPv6 routes, the column
    ipv6_address of the interfaces, and the IPv6 addresses in the column mgmt_addresses of the neighbours
    (IPv4 addresses only otherwise); when a part of it cannot be read,
    the snapshot holds the IPv4 side only, with families (4,), the reason in ipv6_unread and one warning
    line. On nxos, asa and aireos the IPv4 side only, with families None."""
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
    s = ssh(d)
    try:  # as a with block, but for an error of close() after an IPv6 read failed (2026-12-14 ruling R1, below)
        vrf_routes: dict[str, list[Row]] = {}
        junos = d.platform == "junos"  # its XML answers (DESIGN.md 30.3); LLDP, as Junos has no CDP
        answer = s.show(platforms.command(d, "routes") or "") if junos else None
        routes = (junosxml.route_rows(answer, "inet.0", snap=True) if answer is not None else
                  _route_rows(s.show(cmd), snap=True) if (cmd := platforms.command(d, "routes")) else [])
        proofs: dict[str, Output] = {}  # the IPv6 answer that proved a vrf with IPv6 only, kept (DESIGN.md 91.16, 1f-7)
        for name in dict.fromkeys(vrfs):  # each once, in the order given; the vrf column written here
            if junos:
                rows = _read_junos(s, d, name, snap=True, proofs=proofs)
            else:
                out = _read_vrf(s, d, f"{platforms.command(d, 'routes')} vrf {name}", name, snap=True, proofs=proofs)
                rows = [] if name in proofs else _route_rows(out, snap=True)
            vrf_routes[name] = [Row({**_plain(r), "vrf": name}) for r in rows if _get(r, "network")]
        addresses: list[tuple[IP, ...]] | None
        listed: Output | None
        if junos:
            lldp = s.show(platforms.command(d, "lldp") or "")
            neighbors = junosxml.lldp_rows(lldp, snap=True)
            addresses = [_addresses(t) for t in junosxml.lldp_addresses(lldp)]
            listed = s.show(platforms.command(d, "interfaces") or "")
            interfaces = junosxml.interface_rows(listed, snap=True)
        else:  # read whole or not at all (DESIGN.md 91.2 step 1a)
            cdp, ifs = platforms.command(d, "cdp"), platforms.command(d, "interfaces")
            neighbors, addresses = _whole_addresses(s.show(cdp), "cdp", snap=True) if cdp else ([], [])
            listed = s.show(ifs) if ifs else None
            interfaces = _interface_rows(listed, snap=True) if listed is not None else []
        # the same Config that backup() builds, from this session
        config = Config(d, s.show(platforms.command(d, "config") or "").text, _utc_iso(taken))
        why, routes6, column, vrf6 = (_ipv6_side(s, d, answer, listed, interfaces, list(vrf_routes), proofs)
                                      if d.platform in _IPV6 else ("", [], [], {}))
    except BaseException:
        s.close()  # as a with block: an error of close() then goes up in place of the first
        raise
    if not why:
        s.close()  # as a with block, as in 0.3.0: an error of close() goes up
    else:
        try:  # 2026-12-14 ruling R1 (G8, as routes()): an error of close() after an IPv6 failure is added to the reason
            s.close()
        except Exception as e:
            why += f"; closing the session then failed: {type(e).__name__}: {e}".rstrip(".")
    if d.platform not in _IPV6:  # nxos, asa, aireos: nothing IPv6 is sent, the snapshot is 0.3.0's (G12)
        return Snapshot(d.name, d.platform, taken, routes, neighbors, interfaces, config, vrf_routes)
    # 1f-6: the IPv6 side is one whole (G9); 1e-5: mgmt_addresses, the last column of each neighbour row
    neighbors = [Row({**_plain(r), "mgmt_addresses": " ".join(str(a) for a in (addresses[i] if addresses else ())
                                                                if not why or a.version == 4)})
                 for i, r in enumerate(neighbors)]
    if junos:  # junosxml.interface_rows gives ipv6_address; it is kept only when the IPv6 side is read (D35)
        interfaces = [r if not why else Row({c: r[c] for c in r.columns if c != "ipv6_address"}) for r in interfaces]
    if why:
        print(f"warning: {d.name}: snapshot(): the IPv6 part was not read: {why}. The snapshot holds the IPv4 part "
              "only.", file=sys.stderr)  # M35, once, when the snapshot is otherwise complete
        return Snapshot(d.name, d.platform, taken, routes, neighbors, interfaces, config, vrf_routes, families=(4,),
                        ipv6_unread=why)
    if not junos:
        interfaces = [Row({**_plain(r), "ipv6_address": a}) for r, a in zip(interfaces, column)]
    for name in vrf_routes:
        vrf_routes[name] += [Row({**_plain(r), "vrf": name}) for r in vrf6[name] if _get(r, "network")]
    return Snapshot(d.name, d.platform, taken, routes + routes6, neighbors, interfaces, config, vrf_routes,
                    families=(4, 6))


_IPV6 = ("ios", "iosxe", "junos")  # the platforms whose snapshot reads IPv6 (DESIGN.md 91.10 G12)


def _ipv6_side(s: Session, d: Device, answer: Output | None, listed: Output | None, interfaces: list[Row],
               names: list[str], proofs: dict[str, Output]) -> tuple[str, list[Row], list[str], dict[str, list[Row]]]:
    """The IPv6 parts of a snapshot, judged in the order of DESIGN.md 91.10 1f-5, after every IPv4 part: (1) the
    global table, (2) the interface addresses, (3) each vrf in list order. The first part not read ends them: its
    reason, and no later IPv6 command is sent. Else "", the global IPv6 rows, the IPv6 addresses of each interface
    row (ios, iosxe), and the IPv6 rows of each vrf. On junos (1) and (2) come from answers already read: answer,
    its global routes, and listed, its interfaces. proofs: the IPv6 answers kept from the proof of a vrf with IPv6 only,
    read here at the vrf's place and never sent again (DESIGN.md 91.16, 1f-7)."""
    from bogolang.routes import _ipv6, _junos6, _read6  # routes.py imports this module
    nothing: tuple[str, list[Row], list[str], dict[str, list[Row]]] = ("", [], [], {})
    if answer is not None:  # junos
        rows6, why = _junos6(answer, "inet6.0", "")
        if why:
            return why, *nothing[1:]
        command = listed.command if listed is not None else ""
        for r in interfaces:  # U17
            bad = next((x for x in r["ipv6_address"].split(" ") if r["ipv6_address"] and not _v6(x)), None)
            if bad is not None:
                replay = os.environ.get("BOGO_REPLAY")
                tail = (f"; under --replay this answer is the saved file {Path(replay) / d.name / (_slug(command) + '.txt')}"
                        if replay else "")
                return (f"the interface '{r['interface']}' of the answer to '{command}' holds an inet6 address "
                        f"Bogolang cannot read: '{bad}'{tail}"), *nothing[1:]
        column: list[str] = []
    else:  # ios, iosxe
        rows6, why = _ipv6(s, d, "")
        if why:
            return why, *nothing[1:]
        got = _read6(s, d, "show ipv6 interface brief", "", see="addresses")
        if isinstance(got, str):
            return got, *nothing[1:]
        rows, why = _ipv6_interface_rows(got)
        if why:
            return why, *nothing[1:]
        column, why = _merge6(interfaces, rows, listed.command if listed is not None else "", got.command)
        if why:
            return why, *nothing[1:]
    vrf6: dict[str, list[Row]] = {}
    for name in names:
        if name in proofs:  # 1f-7: read at its place, from the answer of its proof
            got = proofs[name]
            vrf6[name], why = _junos6(got, f"{name}.inet6.0", name) if answer is not None else _ipv6_rows(got, name)
        elif answer is not None:  # 1c-4, as routes(d, vrf=X)
            got = _read6(s, d, (platforms.command(d, "routes") or "").replace(" |", f" table {name}.inet6.0 |", 1), name)
            vrf6[name], why = ([], got) if isinstance(got, str) else _junos6(got, f"{name}.inet6.0", name)
        else:  # 1b-6
            vrf6[name], why = _ipv6(s, d, name)
        if why:
            return why, *nothing[1:]
    return "", rows6, column, vrf6


def _v6(text: str) -> bool:
    """A Junos inet6 value: IfAddr reads it as version 6 (U17)."""
    try:
        return IfAddr(text).ip.version == 6
    except ValueError:
        return False


def _merge6(rows4: list[Row], rows6: list[Row], command4: str, command6: str) -> tuple[list[str], str]:
    """The ipv6_address of each IPv4 interface row, in order, and "", or nothing and U16 (DESIGN.md 91.10 1d-b, D44,
    D54, D56): each IPv4 row takes the first IPv6 row of the same interface that no earlier row took. One key per
    row, in a dict (2026-12-14 ruling R2)."""
    free: dict[object, list[int]] = {}  # the rows of each IPv6 interface not yet taken, in answer order
    for j, x in enumerate(rows6):
        free.setdefault(_interface_id(x["interface"]), []).append(j)
    taken = [False] * len(rows6)
    column: list[str] = []
    for r in rows4:
        name = _get(r, "interface")
        left = free.get(_interface_id(name))
        if not left:
            return [], f"the interface '{name}' is in the answer to '{command4}' and not in the answer to '{command6}'"
        j = left.pop(0)
        taken[j] = True
        column.append(rows6[j]["ipv6_address"])
    k = next((k for k, t in enumerate(taken) if not t), None)
    if k is not None:
        return [], (f"the interface '{rows6[k]['interface']}' is in the answer to '{command6}' and not in the answer to "
                    f"'{command4}'")
    return column, ""


def _utc_iso(m: Moment) -> str:
    return m.to_python().astimezone(timezone.utc).isoformat(timespec="seconds")


def load_snapshot(path: str) -> Snapshot:
    """A snapshot saved with .save(path). Contacts no device. Reads the versions 1, 2 and 3: a file of version 1
    or 2 gives families None. ValueError when the file is not a snapshot, is damaged, or was written by another
    snapshot version."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        j = json.loads(text)
    except ValueError as e:
        raise ValueError(f"{path} is not a snapshot file: it is not valid JSON ({e}).") from None
    if not isinstance(j, dict) or j.get("format") != _FORMAT:
        raise ValueError(f"{path} is not a snapshot file: it has no '{_FORMAT}' format mark.")
    v = j.get("version")
    if v not in (1, 2, 3):  # M37a, then M37b, M37c, M37d, then 90.48's checks (DESIGN.md 91.10 section 8)
        raise ValueError(f"{path} is a snapshot of version {v!r}; this Bogolang reads versions 1, 2 and 3.")
    if v != 3:
        for key in ("families", "ipv6_unread"):
            if key in j:
                raise ValueError(f"{path} is a damaged snapshot file: a file of version {v} holds no '{key}'.")
    fam, why = j.get("families"), j.get("ipv6_unread")
    if v == 3:
        if not (isinstance(fam, list) and fam in ([4, 6], [4]) and all(type(f) is int for f in fam)):
            raise ValueError(f"{path} is a damaged snapshot file: 'families' is neither [4, 6] nor [4].")
        if not ((isinstance(why, str) and why != "") if fam == [4] else "ipv6_unread" not in j):
            raise ValueError(f"{path} is a damaged snapshot file: 'ipv6_unread' does not agree with 'families'.")
    try:
        d = Device(name=_text(j, "device"), ip=IP(_text(j, "ip")), platform=_text(j, "platform"))
        taken = Moment(datetime.fromisoformat(_text(j, "taken")))
        return Snapshot(d.name, d.platform, taken, _rows(j, "routes"), _rows(j, "neighbors"), _rows(j, "interfaces"),
                        Config(d, _text(j, "config"), _text(j, "config_taken")), _vrf_tables(j),
                        families=tuple(fam) if v == 3 and isinstance(fam, list) else None,
                        ipv6_unread=why if v == 3 and isinstance(why, str) else "")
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
    """The "vrfs" of a file: none in version 1, a table by vrf name in version 2 (90.48 9.2, 9.3), and in version 3
    only when vrfs were read (DESIGN.md 91.10 1f-8); a table may hold IPv6 rows only, or no row (1f-14)."""
    v = j.get("vrfs")
    if j.get("version") == 1:
        if "vrfs" in j:
            raise ValueError("a file of version 1 holds no 'vrfs'.")
        return {}
    if j.get("version") == 3 and "vrfs" not in j:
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
    vrfs_only_before, vrfs_only_after: the vrfs read by one snapshot only, whose routes are not compared
    ipv6_not_read_before, ipv6_not_read_after: why a snapshot holds no IPv6 part, else ""; the IPv6 routes and
    addresses are compared only when both snapshots read them, and print() shows an IPv6 section when exactly one
    did"""

    # the defaults of a diff built without them, and of one pickled by version 0.3.0 (DESIGN.md 91.10 G13)
    ipv6_not_read_before = ""
    ipv6_not_read_after = ""
    _ipv6 = False  # compare() compared the IPv6 addresses of the interfaces: the ~ line names them (1f-13)

    def __init__(self, routes_added: list[Row], routes_removed: list[Row], neighbors_added: list[Row],
                 neighbors_removed: list[Row], interfaces_added: list[Row], interfaces_removed: list[Row],
                 interfaces_changed: list[tuple[Row, Row]], config: ConfigDiff,
                 vrfs_only_before: list[str] | None = None, vrfs_only_after: list[str] | None = None, *,
                 ipv6_not_read_before: str = "", ipv6_not_read_after: str = "") -> None:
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
        if ipv6_not_read_before:
            self.ipv6_not_read_before = ipv6_not_read_before
        if ipv6_not_read_after:
            self.ipv6_not_read_after = ipv6_not_read_after

    def _ipv6_lines(self) -> list[str]:
        """M36 (DESIGN.md 91.10 1f-12): one line when exactly one snapshot read IPv6."""
        before, after = self.ipv6_not_read_before, self.ipv6_not_read_after
        return ([f"not read before: {before}"] if before and not after else
                [f"not read after: {after}"] if after and not before else [])

    def __bool__(self) -> bool:
        return bool(self.routes_added or self.routes_removed or self.neighbors_added or self.neighbors_removed
                    or self.interfaces_added or self.interfaces_removed or self.interfaces_changed or self.config
                    or self.vrfs_only_before or self.vrfs_only_after or self._ipv6_lines())

    def __str__(self) -> str:
        out: list[str] = []

        def section(title: str, lines: list[str]) -> None:
            if lines:
                out.extend([title, *(f"  {x}" for x in lines)])

        section("Routes", [f"+ {_route_text(r)}" for r in self.routes_added]
                + [f"- {_route_text(r)}" for r in self.routes_removed])
        section("VRFs", [f"{n}: read before only, its routes are not compared" for n in self.vrfs_only_before]
                + [f"{n}: read after only, its routes are not compared" for n in self.vrfs_only_after])
        section("IPv6", self._ipv6_lines())
        section("Neighbours", [f"+ {_neighbor_text(r)}" for r in self.neighbors_added]
                + [f"- {_neighbor_text(r)}" for r in self.neighbors_removed])
        section("Interfaces", [f"+ {_interface_text(r)}" for r in self.interfaces_added]
                + [f"- {_interface_text(r)}" for r in self.interfaces_removed]
                + [f"~ {_interface_key(a)[0]}: {_state_text(a, self._ipv6)}, now {_state_text(b, self._ipv6)}"
                   for a, b in self.interfaces_changed])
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


def _state_text(r: Row, ipv6: bool = False) -> str:
    """The state of an interface as the + - and ~ lines print it; ipv6: the ~ line of 1f-13, when IPv6 is compared."""
    ip, status, proto = _interface_state(r)
    return f"{ip} {status}/{proto}" + (f" ipv6 {_get(r, 'ipv6_address') or 'none'}" if ipv6 else "")


def _interface_text(r: Row) -> str:
    return f"{_interface_key(r)[0]} {_state_text(r)}"


@overload
def compare(a: Snapshot, b: Snapshot) -> SnapshotDiff: ...
@overload
def compare(a: Topology, b: Topology) -> TopologyDiff: ...
def compare(a: Snapshot | Topology, b: Snapshot | Topology) -> SnapshotDiff | TopologyDiff:
    """a is before, b is after: two snapshots of one device, or two topologies.

    Two snapshots: uptimes, hold times and metrics are not compared. The IPv6 routes and the IPv6
    addresses of the interfaces are compared only when both snapshots read them (families (4, 6)).
    Two topologies, such as a plan and the live network: links and devices are compared, addresses are not."""
    if isinstance(a, Topology) or isinstance(b, Topology):
        if not (isinstance(a, Topology) and isinstance(b, Topology)):
            raise ValueError("compare takes two snapshots or two topologies, not one of each.")
        return _compare(a, b)
    if a.device != b.device:
        raise ValueError(f"These snapshots are of two devices, {a.device} and {b.device}. "
                         "Compare two snapshots of the same device.")
    both = a.families == (4, 6) and b.families == (4, 6)  # DESIGN.md 91.10 1f-11
    # 2026-12-14 ruling R9: when IPv6 is not compared, the IPv6 rows of either side are left out, also of a side
    # built by a program; two sides with families None keep 0.3.0's compare, byte for byte (1f-12, cell O/O)
    whole = both or (a.families is None and b.families is None)

    def kept(s: Snapshot, rows: list[Row]) -> list[Row]:
        return rows if whole else [r for r in rows if not _ipv6_row(r)]

    def state(r: Row) -> tuple[str, ...]:
        return _interface_state(r) + ((_get(r, "ipv6_address"),) if both else ())

    ra, rr = _split(kept(a, a.routes), kept(b, b.routes), _route_key)
    def named(name: str, rows: list[Row]) -> list[Row]:  # a vrf row is named by its table, never by its own column
        return [r if _get(r, "vrf") == name else Row({**_plain(r), "vrf": name}) for r in rows]

    for name in a.vrf_routes:  # each vrf read by both, after the global table (90.48 8.3)
        if name in b.vrf_routes:
            added, removed = _split(named(name, kept(a, a.vrf_routes[name])), named(name, kept(b, b.vrf_routes[name])),
                                    _route_key)
            ra, rr = ra + added, rr + removed
    na, nr = _split(a.neighbors, b.neighbors, _neighbor_key)
    ia, ir = _split(a.interfaces, b.interfaces, _interface_key)
    before = {_interface_key(r): r for r in a.interfaces}
    changed = [(before[_interface_key(r)], r) for r in b.interfaces
               if _interface_key(r) in before and state(before[_interface_key(r)]) != state(r)]
    found = SnapshotDiff(ra, rr, na, nr, ia, ir, changed, diff(a.config, b.config),
                         [n for n in a.vrf_routes if n not in b.vrf_routes], [n for n in b.vrf_routes if n not in a.vrf_routes],
                         ipv6_not_read_before=_why(a), ipv6_not_read_after=_why(b))
    found._ipv6 = both
    return found


def _ipv6_row(r: Row) -> bool:
    """A route row whose network is an IPv6 address."""
    try:
        return ipaddress.ip_address(_get(r, "network")).version == 6
    except ValueError:
        return False


def _no_ipv6(platform: str) -> str:
    """Why a table or a snapshot holds no IPv6 part when nothing else says why: U9 on a platform with no IPv6
    reader, else U15b (DESIGN.md 91.10 1f-10, D65)."""
    if platform in _IPV6:
        return ("it is a snapshot that holds no IPv6 part: it was saved by an earlier version of Bogolang, or built by "
                "a program")
    return f"on platform {platform} this version of Bogolang reads the IPv4 table only"


def _why(s: Snapshot) -> str:
    """The reason a snapshot holds no IPv6 part, or "" when it read it (the cells of 1f-12)."""
    return "" if s.families == (4, 6) else s.ipv6_unread if s.families else _no_ipv6(s.platform)
