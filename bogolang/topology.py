"""Neighbours from CDP and LLDP, and the topology they draw (DESIGN.md 21.7).

Read-only: one session per device, two show commands. With BOGO_REPLAY set, saved outputs are read.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from bogolang import junosxml, platforms
from bogolang.device import Device, Output, Row, ssh
from bogolang.net import IP, Intf

__all__ = ["Neighbor", "Link", "Topology", "neighbors", "topology"]


def _key(name: str) -> str:
    """The name without its domain part, in small letters: SW1.example.net and sw1 are the same."""
    return name.strip().split(".")[0].lower()


def _ip(text: str) -> IP | None:
    try:
        return IP(text)
    except ValueError:
        return None


def _port(text: str) -> str:
    """The short form when Intf can read it, else the text as announced."""
    try:
        return Intf(text).short
    except ValueError:
        return text


@dataclass
class Neighbor:
    """One neighbour seen by CDP or LLDP, from neighbors().

    device: the device that sees it; local_port: its own port
    name: the neighbour's name; port: the neighbour's port as it announces it
    platform: the neighbour's model or software as announced, or empty
    ip: its management address, or None
    source: "cdp", "lldp" or "cdp+lldp" (CDP values first, gaps filled from LLDP)"""

    device: str
    local_port: Intf
    name: str
    port: str
    platform: str
    ip: IP | None
    source: str

    # Not fields: the numbers a Junos device gives its own port and the neighbour's (DESIGN.md 37).
    # topology() uses them to find the name of the far port. Empty everywhere else.
    _local_id = ""
    _remote_id = ""

    def __repr__(self) -> str:
        return f"Neighbor({self.device} {self.local_port} -> {self.name} {self.port}, {self.source})"


class Link(NamedTuple):
    """One cable of a Topology: device a, its port a_port, device b, its port b_port."""

    a: str
    a_port: str
    b: str
    b_port: str


# what an answer holds when it has entries, or when the device refused the command (DESIGN.md 75.2)
_UNREAD = {"CDP": re.compile(r"Device ID|^\s*%", re.IGNORECASE | re.MULTILINE),
           "LLDP": re.compile(r"Chassis id|^\s*%", re.IGNORECASE | re.MULTILINE)}


def _rows(out: Output, protocol: str, name: str) -> list[Row] | None:
    """A protocol that is off gives no neighbours. An output the template cannot read gives None, and
    one line on the error output says so (DESIGN.md 75.2)."""
    if "is not enabled" in out.text:
        return []
    try:
        rows = out.table()
        # a reader that never fails gives no row for a form it does not know: entries that are
        # there and not read, or a line of refusal from the device, are not "no neighbours".
        # Rows that name no neighbour are not read either (DESIGN.md 81.8 point 15).
        if any(_name(r) for r in rows) or not _UNREAD[protocol].search(out.text):
            return rows
    except RuntimeError:  # the parsing package itself is missing: a real error
        raise
    except Exception:
        pass
    # one write, so that lines from the threads of topology() stay whole
    print(f"neighbors(): the {protocol} answer of {name} could not be read. It gives no neighbours.\n",
          end="", file=sys.stderr)
    return None


def _name(r: Row) -> str:
    return r["neighbor_name" if "neighbor_name" in r.columns else "chassis_id"].strip()  # AireOS: chassis_id


def _read(d: Device, rows: list[Row], source: str) -> list[Neighbor]:
    found: list[Neighbor] = []
    for r in rows:
        cols = r.columns
        name = _name(r)
        # a controller's own port is a number (1, Port 1): it is named WlcPort1
        wlc = re.fullmatch(r"(?:port\s*-?\s*)?(\d+)", r["local_interface"].strip(), re.IGNORECASE)
        try:
            if d.platform == "junos":  # a Junos name is kept as written (DESIGN.md 30.3)
                local = Intf.exact(r["local_interface"])
            else:
                local = Intf(f"WlcPort{wlc.group(1)}" if wlc and d.platform == "aireos" else r["local_interface"])
        except ValueError:
            continue  # a local port Intf cannot read: skipped (contract)
        if not name:
            continue  # ponytail: LLDP without a system name is skipped; use the chassis id if that matters
        port = r["neighbor_port_id"] if "neighbor_port_id" in cols and r["neighbor_port_id"] else r["neighbor_interface"]
        platform = r["platform"] if "platform" in cols else ""
        n = Neighbor(d.name, local, name, port.strip(), platform.strip(),
                     _ip(r["mgmt_address"]) if "mgmt_address" in cols else None, source)
        if "local_port_number" in cols:
            n._local_id, n._remote_id = r["local_port_number"], r["neighbor_port_number"]
        found.append(n)
    return found


def neighbors(d: Device) -> list[Neighbor]:
    """The neighbours CDP and LLDP see on d, one entry per neighbour and local port, sorted by local port."""
    return _neighbors(d)[0]


def _neighbors(d: Device) -> tuple[list[Neighbor], bool]:
    """neighbors(), and whether no answer could be read while none said its protocol was off."""
    if not (platforms.has(d.platform, "cdp") or platforms.has(d.platform, "lldp")):
        platforms.netmiko_name(d.platform)  # an unknown platform says so first
        ok = [p for p in platforms.NETMIKO if platforms.has(p, "cdp") or platforms.has(p, "lldp")]
        other = (" A netmiko: platform gets sessions, show, run and saved outputs only."
                 if d.platform.startswith("netmiko:") else "")
        raise ValueError(f"neighbors() does not work on platform '{d.platform}' ({d.name}). "
                         f"Supported platforms: {', '.join(ok)}.{other}")
    cdp_cmd, lldp_cmd = platforms.command(d, "cdp"), platforms.command(d, "lldp")
    with ssh(d) as s:
        # _read(warn=False): _rows says a refused answer in its own line (DESIGN.md 75.2, 81.2)
        cdp_rows = _rows(s._read(cdp_cmd, warn=False), "CDP", d.name) if cdp_cmd else []
        lldp_rows: list[Row] | None
        if d.platform == "junos":  # its XML answer: an unreadable one is an error, never no neighbour
            lldp_rows = junosxml.lldp_rows(s.show(lldp_cmd or ""))
        else:
            lldp_rows = _rows(s._read(lldp_cmd, warn=False), "LLDP", d.name) if lldp_cmd else []
    # blind: every answer asked for was unreadable (a command the platform lacks is no answer)
    blind = (None in (cdp_rows, lldp_rows) and (cdp_rows is None or not cdp_cmd)
             and (lldp_rows is None or not lldp_cmd))
    cdp, lldp = _read(d, cdp_rows or [], "cdp"), _read(d, lldp_rows or [], "lldp")
    merged: dict[tuple[Intf, str], Neighbor] = {}
    for n in cdp:
        merged.setdefault((n.local_port, _key(n.name)), n)
    for n in lldp:
        old = merged.get((n.local_port, _key(n.name)))
        if old is None:
            merged[(n.local_port, _key(n.name))] = n
        elif old.source == "cdp":  # CDP values first, gaps filled from LLDP
            old.port, old.platform = old.port or n.port, old.platform or n.platform
            old.ip = old.ip if old.ip is not None else n.ip
            old.source = "cdp+lldp"
    return sorted(merged.values(), key=lambda n: (n.local_port, n.name.lower())), blind


class Topology:
    """The devices and cables CDP and LLDP see. Built by topology()."""

    def __init__(self, nodes: list[str], links: list[Link], failed: list[tuple[str, str]]) -> None:
        self.nodes = nodes
        self.links = links
        self.failed = failed

    def _check(self, name: str) -> None:
        if name not in self.nodes:
            raise ValueError(f"'{name}' is not a node of this topology.")

    def neighbors_of(self, name: str) -> list[str]:
        """The names linked to this node, sorted. ValueError when name is not a node."""
        self._check(name)
        out = {k.b for k in self.links if k.a == name} | {k.a for k in self.links if k.b == name}
        out.discard(name)
        return sorted(out)

    def path(self, a: str, b: str) -> list[str]:
        """The names from a to b with the fewest hops, both ends included. [] when there is no way.

        Hops are counted in what CDP and LLDP see: cables, not routing. It is not the path a packet takes."""
        self._check(a)
        self._check(b)
        before: dict[str, str] = {a: a}
        todo = deque([a])
        while todo:
            here = todo.popleft()
            if here == b:
                way = [b]
                while way[-1] != a:
                    way.append(before[way[-1]])
                return way[::-1]
            for nxt in self.neighbors_of(here):
                if nxt not in before:
                    before[nxt] = here
                    todo.append(nxt)
        return []

    def save(self, path: str) -> None:
        """Write .json, .csv or .dot, chosen by the file ending."""
        ending = Path(path).suffix.lower()
        if ending == ".json":
            data = {"nodes": self.nodes, "links": [k._asdict() for k in self.links],
                    "failed": [{"name": n, "reason": r} for n, r in self.failed]}
            Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        elif ending == ".csv":
            with open(path, "w", encoding="utf-8", newline="") as f:
                csv.writer(f).writerows([list(Link._fields), *self.links])
        elif ending == ".dot":
            def q(s: str) -> str:
                return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
            lines = ["graph topology {", *[f"  {q(n)};" for n in self.nodes]]
            lines += [f"  {q(k.a)} -- {q(k.b)} [taillabel={q(k.a_port)}, headlabel={q(k.b_port)}];" for k in self.links]
            Path(path).write_text("\n".join([*lines, "}", ""]), encoding="utf-8")
        else:
            raise ValueError(f"'{path}': a topology is saved as .json, .csv or .dot.")

    def __repr__(self) -> str:
        return f"Topology({len(self.nodes)} nodes, {len(self.links)} links, {len(self.failed)} failed)"


def _one(d: Device) -> list[Neighbor] | str:
    try:
        found, blind = _neighbors(d)
    except Exception as e:
        return str(e) or type(e).__name__
    return "the neighbour answers could not be read" if blind else found


def topology(devices: list[Device], parallel: int = 10) -> Topology:
    """Read the neighbours of every device, `parallel` at a time. A device that fails goes to .failed."""
    if isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        raise ValueError(f"parallel needs a whole number of 1 or more, not {parallel!r}")
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        results = list(pool.map(_one, devices))  # in the order of the list
    known = {_key(d.name): d.name for d in devices}
    for res in results:  # a name outside the inventory keeps its first spelling in sorted order
        for n in sorted(res, key=lambda n: n.name) if isinstance(res, list) else []:
            known.setdefault(_key(n.name), n.name)
    failed: list[tuple[str, str]] = []
    seen: list[tuple[str, Intf, str, str]] = []  # (local device, local port, neighbour, its port as announced)
    # a port announced as a number: its name is what the device at the other end calls that number
    numbers = {(_key(d.name), n._local_id): n.local_port.short
               for d, res in zip(devices, results) if isinstance(res, list) for n in res if n._local_id}
    for d, res in zip(devices, results):
        if isinstance(res, str):
            failed.append((d.name, res))
        else:
            seen += [(d.name, n.local_port, known[_key(n.name)],
                      numbers.get((_key(n.name), n._remote_id), n.port) if n._remote_id else n.port) for n in res]
    links: list[Link] = []
    used: set[int] = set()
    for i, (a, x, b, p) in enumerate(seen):
        if i in used:
            continue
        used.add(i)
        # the same cable seen from the other end: B reports A, each port matches the other side's local port
        j = next((j for j, (b2, y, a2, q) in enumerate(seen) if j not in used and (b2, a2) == (b, a)
                  and _port(p) == y.short and _port(q) == x.short), None)
        if j is not None:
            used.add(j)
            link = Link(a, x.short, b, seen[j][1].short)
        else:
            link = Link(a, x.short, b, _port(p))
        links.append(link if (link.a, link.a_port) <= (link.b, link.b_port) else Link(link.b, link.b_port, link.a, link.a_port))
    return Topology(sorted(set(known.values())), sorted(set(links)), failed)
