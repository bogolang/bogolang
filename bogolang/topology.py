"""Neighbours from CDP and LLDP, and the topology they draw (DESIGN.md 21.7).

Read-only: one session per device, two show commands. With BOGO_REPLAY set, saved outputs are read.
"""
from __future__ import annotations

import csv
import ipaddress
import json
import re
import sys
from collections import Counter, deque
from collections.abc import Collection, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, NoReturn, cast

from bogolang import junosxml, platforms
from bogolang.device import Device, Output, Row, _cut, _one_end, _tfail, ssh
from bogolang.net import IP, MAC, Intf
from bogolang.report import Picture

__all__ = ["Neighbor", "Link", "Topology", "TopologyDiff", "neighbors", "topology"]


def _form(name: str) -> str:
    """A name as it is compared (91.28 TN-1): small letters, no dot at the end, no serial in brackets after a domain."""
    low = name.strip().lower().rstrip(". ")
    head, _, tail = low.partition("(")
    return head.rstrip(". ") if "." in head and re.fullmatch(r"[^()]*\)(?:[. ]*\([^()]*\))*", tail) else low


def _starts(name: str) -> list[str]:
    """The form of a name, then each beginning of it up to a dot. An address has no beginning: 192 is not 192.0.2.5."""
    form = _form(name)
    return [form] if _is_address(form) else [form, *(form[:m.start()] for m in re.finditer(r"\.", form))]


def _fits(x: str, y: str) -> bool:
    """Two names of one device (91.28 TN-3): the same form, or one is a beginning of the other. Two domains are two devices."""
    a, b = _starts(x), _starts(y)
    return a[0] in b or b[0] in a


def _fitting(names: Collection[str], others: Collection[str]) -> dict[str, list[str]]:
    """Per name the others it fits, for topology() and for compare(). _fits() for many names, with no pair looked at twice."""
    whole: dict[str, list[str]] = {}
    longer: dict[str, list[str]] = {}
    for y in others:
        form, *starts = _starts(y)
        whole.setdefault(form, []).append(y)
        for p in starts:
            longer.setdefault(p, []).append(y)
    return {x: [y for p in _starts(x) for y in whole.get(p, ())] + longer.get(_form(x), []) for x in names}


def _groups(forms: set[str], apart: Mapping[str, set[str]]) -> tuple[dict[str, str], set[str]]:
    """Per form the form of its device, and the short names in doubt (91.28 TN-4). apart: the forms that are not it."""
    fit = _fitting(forms, forms)
    of: dict[str, str] = {}
    doubt: set[str] = set()
    for p in sorted(forms, key=len, reverse=True):
        may = {of[x] for x in fit[p] if len(x) > len(p)} - {of.get(x, p) for x in apart.get(p, ())}
        if len(may) > 1:
            doubt.add(p)
        of[p] = may.pop() if len(may) == 1 else p
    return of, doubt


def _natural(text: str) -> tuple[list[object], str]:
    """The order of names of DESIGN.md 91.26 (6-20): runs of digits compare as numbers; equal ones are settled by the plain text."""
    # a number as (its length, its digits): no int(), which refuses a very long run
    parts: list[object] = [(len(p.lstrip("0")), p.lstrip("0")) if i % 2 else p
                           for i, p in enumerate(re.split("([0-9]+)", text))]
    return parts, text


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
    ip: its management address: the IPv4 address the answer gives for it, else the first IPv6 address of
        addresses that is not link-local, multicast, loopback or unspecified; None when there is none
    source: "cdp", "lldp" or "cdp+lldp" (CDP values first, gaps filled from LLDP)
    addresses: every management address the neighbour announces, both families, link-local ones included,
        in the order of the answer, each once"""

    device: str
    local_port: Intf
    name: str
    port: str
    platform: str
    ip: IP | None
    source: str
    addresses: tuple[IP, ...] = ()  # last, with a default: a 0.3.0 call and a pickled 0.3.0 object work (D60)

    # Not fields: the numbers a Junos device gives its own port and the neighbour's (DESIGN.md 37).
    # topology() uses them to find the name of the far port. Empty everywhere else.
    _local_id = ""
    _remote_id = ""
    _also = ""  # the longest name of it on that port, when name is a shorter one (91.28 TN-10)
    _old = cast("IP | None", None)  # the ip of 0.3.0, for the merge of CDP and LLDP (91.10 1e-3); not a field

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

# --- a list of neighbours read whole or not at all (DESIGN.md 91.2, 1a-4 to 1a-6) --------------------------
_CDP_ENTRY = re.compile(r"^Device ID:")  # with or without a space after the colon
_LLDP_ENTRY = re.compile(r"^Local\s+Intf:")  # ios and iosxe: one entry, one local port
_NX_LLDP_ENTRY = re.compile(r"^[Cc]hassis\s+[iI][dD]:")  # nxos: the answer cut at each Chassis id line, any case of id
_SYSTEM_NAME = re.compile(r"^[Ss]ystem\s+[Nn]ame:\s*(.*?)\s*$")
# nxos LLDP: the local port and the neighbour's port of an entry (91.5 R1, R9); the chassis id is its first line
_NX_IDS = (re.compile(r"^[Ll]ocal\s+[Pp]ort\s+[iI][dD]:\s*(.*?)\s*$"), re.compile(r"^[Pp]ort\s+[iI][dD]:\s*(.*?)\s*$"))
_BLOCK = re.compile(r"^(?:Entry address\(es\):|Management address\(es\):|Interface address\(es\):|Mgmt address\(es\):"
                    r"|Management Addresses:)\s*$")
_NX_BLOCK = re.compile(r"^Interface address\(es\):\s*\d+\s*$")  # on nxos a number may follow the colon
# the address lines a block may hold: (family, pattern); "oid" is LLDP's OID line, a dotted number line under it
_CDP_LINES = [(4, re.compile(r"^\s+IP address:\s+(\S+)\s*$")),
              (6, re.compile(r"^\s+IPv6 address:\s+(\S+)(?:\s+\([^()]*\))?\s*$"))]
_FORMS = {("cdp", "ios"): _CDP_LINES, ("cdp", "iosxe"): _CDP_LINES, ("cdp", "aireos"): _CDP_LINES,
          ("cdp", "nxos"): [(4, re.compile(r"^\s+IPv4 Address:\s+(\S+)\s*$")),
                            (6, re.compile(r"^\s+IPv6 Address:\s+(\S+)\s*$"))],
          ("lldp", "ios"): [(4, re.compile(r"^\s+IP:\s+(\S+)\s*$")), (6, re.compile(r"^\s+IPV6:\s+(\S+)\s*$")),
                            (0, re.compile(r"^\s+OID:\s*$")),
                            (-1, re.compile(r"^\s+Other:\s+\S.*$"))]}  # 91.4 T4: passed over, not kept
_FORMS[("lldp", "iosxe")] = _FORMS[("lldp", "ios")]
_DOTTED = re.compile(r"^\s+[\d.]+\s*$")
# ios and iosxe LLDP: a line the layout of ntc-templates refuses, seen in an answer of IOS-XE 26.02.1 (91.12 E3)
# ASCII digits, spaces and tabs only, then the line end (91.12 R6)
_AGE = re.compile(r"Age:[ \t]+[0-9]+[ \t]+seconds[ \t]*(?:\r\n|\r|\n)?")
# an address line outside any block (91.2 X20: an address after a blank line that ended its block)
_LOOSE = re.compile(r"^\s+(?:IP|IPv4|IPv6|IPV6)(?:\s+[Aa]ddress)?:\s", re.IGNORECASE)
# the block whose first IPv4 address is the address of an entry (1a-6)
_ENTRY_BLOCK = {"nxos": "Mgmt address(es):"}
# the blocks whose address lines are the addresses of an entry, in the order they are listed (DESIGN.md 91.10 1e-1)
_ADDRESS_BLOCKS = {("cdp", "nxos"): ("Mgmt address(es):", "Interface address(es):"),
                   ("lldp", "ios"): ("Management Addresses:",), ("lldp", "iosxe"): ("Management Addresses:",)}


def _addresses(texts: list[str]) -> tuple[IP, ...]:
    """The addresses of these texts, each once, in order; a zone after an IPv6 address is cut off (D68), and a text
    IP() cannot read is passed over (P5)."""
    found: list[IP] = []
    for t in texts:
        a = _ip(t.split("%", 1)[0])
        if a is not None and a not in found:
            found.append(a)
    return tuple(found)


def _usable(a: IP) -> bool:
    """Whether a person can reach a device by it: not link-local, multicast, loopback or unspecified."""
    p = a.to_python()
    return not (p.is_link_local or p.is_multicast or p.is_loopback or p.is_unspecified)


def _pick(old: IP | None, addresses: tuple[IP, ...], platform: str, keep: bool, ipv4: bool) -> IP | None:
    """Neighbor.ip by the rules of DESIGN.md 91.10 1e-2. old: the ip of 0.3.0; keep: it is the value of nxos LLDP
    (rule 1); ipv4: an IPv4 address of addresses may be taken (rule 5: Junos only; never on CDP, rule 4)."""
    if old is not None and (old.version == 4 or keep):  # rules 1 and 2
        return old
    if platform == "junos" and old is None:  # rule 3: the first address did not read, or there is none
        return None
    if ipv4 and (a4 := next((a for a in addresses if a.version == 4), None)) is not None:  # rule 5
        return a4
    if any(a.version == 4 for a in addresses):  # rule 6 only when addresses holds no IPv4 address (91.12 E8)
        return None
    for a in addresses:  # rule 6
        if a.version == 6 and _usable(a):
            return a
    return None


def _family(text: str, version: int) -> bool:
    try:
        return ipaddress.ip_address(text).version == version
    except ValueError:
        return False


def _unwhole(out: Output, protocol: str, rows: list[Row]) -> tuple[list[Row], str, str, list[tuple[IP, ...]] | None]:
    """The rows of a CDP or LLDP answer (protocol "cdp" or "lldp"), with the IPv4 address of each CDP entry read
    from its address block, when the answer is read whole (DESIGN.md 91.2, 1a-4 to 1a-6); else the first sentence
    of M23 or M24 and the rest of it, and the rows as given. Last, the addresses of each row's entry (91.10 1e-1),
    or None on nxos LLDP, where the row's address is the only one read."""
    d, c, p = out.device, out.command, out.device.platform
    lines = _one_end(out.text).splitlines()  # 91.5 R7
    start = _CDP_ENTRY if protocol == "cdp" else _NX_LLDP_ENTRY if p == "nxos" else _LLDP_ENTRY
    forms = _FORMS.get((protocol, p), [])
    names: list[str] = []  # per entry: its name (the Device ID, else the System Name)
    named: list[bool] = []  # per entry, nxos LLDP: a System Name of one word
    ids: list[list[str]] = []  # per entry, nxos LLDP: local port, port, chassis id (a line end: two texts, 91.5 R9)
    chassis = 0  # LLDP: the Chassis id lines (91.5 R2)
    first4: list[str] = []  # per entry, CDP: its IPv4 address (1a-6)
    held: list[dict[str, list[str]]] = []  # per entry: the address texts of each block (1e-1)
    bad: tuple[int, str] | None = None  # M24: the first address line not read, and its entry's name
    block, at, oid = "", -1, 0  # the block header the line is under, the entry, the OID line waiting for its number
    for n, x in enumerate(lines, 1):
        chassis += protocol == "lldp" and bool(_NX_LLDP_ENTRY.match(x))
        if block and (not x.strip() or not x[:1].isspace()):  # a blank line or a line not indented ends a block
            if oid and bad is None:
                bad = (oid, names[at] if at >= 0 else "")
            block, oid = "", 0
        if start.match(x):
            names.append(x.split(":", 1)[1].strip() if protocol == "cdp" else "")
            named.append(False)
            ids.append(["", "", x.split(":", 1)[1].strip()])
            first4.append("")
            held.append({})
            at = len(names) - 1
            continue
        if protocol == "lldp" and at >= 0 and (m := _SYSTEM_NAME.match(x)):
            names[at] = names[at] or m[1]
            named[at] = named[at] or bool(re.fullmatch(r"\S+", m[1]))
        for i, rx in enumerate(_NX_IDS if p == "nxos" and at >= 0 else ()):
            if m := rx.match(x):
                ids[at][i] = m[1] if ids[at][i] in ("", m[1]) else "\n"  # a line end matches no row
        if block:
            where = oid or n  # 91.5 R4: a line under an OID line that is not its number names the OID line
            if oid:  # the dotted number under an OID line
                ok, oid = bool(_DOTTED.match(x)), 0
            else:
                hit = next(((v, m) for v, f in forms if (m := f.match(x))), None)
                ok = hit is not None and (hit[0] <= 0 or _family(hit[1][1], hit[0]))
                if hit and hit[0] == 0:
                    oid = n
                elif ok and hit and hit[0] > 0 and at >= 0:
                    held[at].setdefault(block, []).append(hit[1][1])
                    if hit[0] == 4 and not first4[at] and block == _ENTRY_BLOCK.get(p, "Entry address(es):"):
                        first4[at] = hit[1][1]
            if not ok and bad is None:
                bad = (where, names[at] if at >= 0 else "")
            continue
        if _BLOCK.match(x) or (p == "nxos" and _NX_BLOCK.match(x)):
            block, oid = x.split(":", 1)[0].strip() + ":", 0
        elif _LOOSE.match(x) and bad is None:
            bad = (n, names[at] if at >= 0 else "")
    if block and oid and bad is None:
        bad = (oid, names[at] if at >= 0 else "")
    tail = " The whole answer is the .text of s.show(\"{}\") on a session from ssh(d).".format(c)
    k = len(names)
    if protocol == "cdp":  # 1a-4: one entry, one row, each with both ports
        j = sum(1 for r in rows if r["local_interface"].strip() and r["neighbor_interface"].strip())
        whole = k == len(rows) == j
    elif p == "nxos":  # an entry with no name of one word is read and gives no row
        mine = [tuple(q) for q, y in zip(ids, named) if y]  # 91.5 R1, R9: each row with the ids of its entry
        found = pos = 0  # a row that matches moves on past its entry; one that matches none moves nothing
        for r in rows:
            if (q := tuple(r[k].strip() for k in ("local_interface", "neighbor_interface", "chassis_id"))) in mine[pos:]:
                pos += mine[pos:].index(q) + 1
                found += 1
        j = found + named.count(False)
        whole = len(rows) == named.count(True) == found
    else:  # ios, iosxe: a row with a local port for each Local Intf line, and as many Chassis id lines (91.5 R2)
        j = sum(1 for r in rows if r["local_interface"].strip())
        whole = k == j == chassis
        k, j = max(k, chassis), min(j, chassis)
    if not whole:
        return rows, (f"{d.name} answered '{c}' with {k} neighbour entries, and the known layout read {j} of "
                      "them."), " A list read from it could lack neighbours, so no list is given." + tail, None
    if bad is not None:
        return rows, (f"{d.name} answered '{c}' with an address line Bogolang cannot read under the neighbour "
                      f"'{bad[1]}', line {bad[0]}: '{_cut(lines[bad[0] - 1].rstrip(), 120)}'."), \
            " A list read without it could lack an address, so no list is given." + tail, None
    order = _ADDRESS_BLOCKS.get((protocol, p), ("Entry address(es):", "Management address(es):"))
    each = [_addresses([a for b in order for a in h.get(b, [])]) for h in held]  # per entry, its blocks in order
    if protocol == "cdp":  # 1a-6: the address lines joined to the rows by entry order
        rows = [Row({**{x: r[x] for x in r.columns}, "mgmt_address": a}) if "mgmt_address" in r.columns else r
                for r, a in zip(rows, first4)]
        return rows, "", "", each
    if p == "nxos":  # 1e-1: the address the layout reads, nothing else (D61)
        return rows, "", "", None
    # ios, iosxe LLDP: each row with a local port, in order, takes the addresses of its entry (91.10 5.2)
    take = iter(each)
    return rows, "", "", [next(take, ()) if r["local_interface"].strip() else () for r in rows]


def _whole_rows(out: Output, protocol: str, snap: bool) -> list[Row]:
    """The rows of a CDP or LLDP answer for snapshot(): read whole, or a ValueError (M23, M24)."""
    return _whole_addresses(out, protocol, snap)[0]


def _whole_addresses(out: Output, protocol: str, snap: bool) -> tuple[list[Row], list[tuple[IP, ...]] | None]:
    """_whole_rows, and the addresses of each row's entry as _unwhole gives them (DESIGN.md 91.10 1e-5)."""
    rows, first, rest, each = _unwhole(out, protocol, out.table())
    if first:
        raise _tfail(out, first + rest, snap)
    return rows, each


_Got = tuple[list[Row], list[tuple[IP, ...]] | None]  # the rows of an answer, and the addresses of each (_unwhole)


def _rows(out: Output, protocol: str, name: str) -> _Got | None:
    """A protocol that is off gives no neighbours. An output the template cannot read gives None, and
    one line on the error output says so (DESIGN.md 75.2). So does an answer not read whole (91.2 1a-7, M25)."""
    if "is not enabled" in out.text:
        return [], []
    try:
        layout = out
        if protocol == "LLDP" and out.device.platform in ("ios", "iosxe"):  # 91.12 E3: only that line is passed over
            layout = Output("".join(x for x in out.text.splitlines(keepends=True) if not _AGE.fullmatch(x)),
                            out.command, out.device)
        rows = layout.table()
        rows, first, _, found = _unwhole(out, protocol.lower(), rows)
        if first:  # one write, so that lines from the threads of topology() stay whole
            print(f"neighbors(): the {protocol} answer of {name} could not be read whole: {first} It gives no "
                  "neighbours.\n", end="", file=sys.stderr)
            return None
        # a reader that never fails gives no row for a form it does not know: entries that are
        # there and not read, or a line of refusal from the device, are not "no neighbours".
        # Rows that name no neighbour are not read either (DESIGN.md 81.8 point 15).
        if any(_name(r) for r in rows) or not _UNREAD[protocol].search(out.text):
            return rows, found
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


def _read(d: Device, got: _Got, source: str) -> list[Neighbor]:
    rows, each = got
    found: list[Neighbor] = []
    for i, r in enumerate(rows):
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
        old = _ip(r["mgmt_address"]) if "mgmt_address" in cols else None  # the ip of 0.3.0
        if each is not None:
            addresses = each[i] if i < len(each) else ()
        else:  # nxos LLDP: the layout's address when it is IPv4 (D61); Junos gives its own list (1e-1)
            addresses = (old,) if old is not None and old.version == 4 else ()
        n = Neighbor(d.name, local, name, port.strip(), platform.strip(),
                     # rule 5 gives a value on Junos only (91.10 1e-2; 91.12 R7)
                     _pick(old, addresses, d.platform, d.platform == "nxos" and source == "lldp", d.platform == "junos"),
                     source, addresses)
        n._old = old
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
        cdp_rows = _rows(s._read(cdp_cmd, warn=False), "CDP", d.name) if cdp_cmd else ([], [])
        lldp_rows: _Got | None
        if d.platform == "junos":  # its XML answer: an unreadable one is an error, never no neighbour
            answer = s.show(lldp_cmd or "")
            lldp_rows = junosxml.lldp_rows(answer), [_addresses(t) for t in junosxml.lldp_addresses(answer)]
        else:
            lldp_rows = _rows(s._read(lldp_cmd, warn=False), "LLDP", d.name) if lldp_cmd else ([], [])
    # blind: every answer asked for was unreadable (a command the platform lacks is no answer)
    blind = (None in (cdp_rows, lldp_rows) and (cdp_rows is None or not cdp_cmd)
             and (lldp_rows is None or not lldp_cmd))
    cdp, lldp = _read(d, cdp_rows or ([], []), "cdp"), _read(d, lldp_rows or ([], []), "lldp")
    merged: dict[tuple[Intf, str], Neighbor] = {}
    ports: dict[Intf, set[str]] = {}
    for n in cdp + lldp:
        ports.setdefault(n.local_port, set()).add(_form(n.name))
    of = {port: _groups(forms, {})[0] for port, forms in ports.items()}
    for n in cdp:
        merged.setdefault((n.local_port, of[n.local_port][_form(n.name)]), n)
    for n in lldp:
        k = (n.local_port, of[n.local_port][_form(n.name)])
        old = merged.get(k)
        if old is None:
            merged[k] = n
        elif old.source == "cdp":  # CDP values first, gaps filled from LLDP
            old.port, old.platform = old.port or n.port, old.platform or n.platform
            # 1e-3: CDP's addresses then LLDP's; ip by 1e-2 on the merged entry, from 0.3.0's merged value
            old.addresses += tuple(a for a in n.addresses if a not in old.addresses)
            was = old._old if old._old is not None else n._old
            old.ip = _pick(was, old.addresses, d.platform, d.platform == "nxos" and old._old is None, False)
            old._old, old.source = was, "cdp+lldp"
    for n in cdp + lldp:  # one entry stands for all of a device: its longest name is kept, in whatever order they came
        old = merged[(n.local_port, of[n.local_port][_form(n.name)])]
        if len(_form(n.name)) > len(_form(_full(old))):
            old._also = n.name
    return sorted(merged.values(), key=lambda n: (n.local_port, n.name.lower())), blind


# --- a topology as a text, and two topologies compared (DESIGN.md 91.27) -----------------------------------
# one word of a line of the text, and the spaces after it
_WORD = re.compile(r'("(?:[^"\\]|\\.)*"|[^ "]+)(?: +|$)')
_BRANCH = re.compile(r"((?:[│| ]  )*)(├─|└─|\|-|`-) +(.*)")


def _bare(name: str) -> bool:
    """A name the text may write without quotes (Y-21): never one that looks like a branch, a mark or a comment."""
    return (name.isprintable() and name[:1].isalnum() and "(*)" not in name
            and not any(c in ' "' or "\u2500" <= c <= "\u257f" for c in name))


def _written(name: str, ascii: bool = False) -> str:
    """A name in the text: bare, or a JSON text (Y-22), which never breaks a line and never hides a sign."""
    if _bare(name) and (name.isascii() or not ascii):
        return name
    return json.dumps(name, ensure_ascii=ascii or not name.isprintable())


def _written_port(port: str, ascii: bool = False) -> str:
    return _written(port, ascii) if port else "?"  # Y-20: a port not known


def _devices(t: Topology) -> list[str]:
    """Every device of a topology, each once, in the natural order (6-18, Y-10)."""
    return sorted({*t.nodes, *(k.a for k in t.links), *(k.b for k in t.links), *(n for n, _ in t.failed)}, key=_natural)


def _turned(k: Link) -> Link:
    """The link with its lower end first, in the natural order (6-21)."""
    a, b = (_natural(k.a), _natural(k.a_port)), (_natural(k.b), _natural(k.b_port))
    return k if a <= b else Link(k.b, k.b_port, k.a, k.a_port)


class Topology:
    """The devices and cables CDP and LLDP see. Built by topology().

    addresses: for each name of nodes, the addresses that are known, IPv4 and IPv6: the ip of the Device
        first, then what the neighbours announce for it, link-local ones included, each once"""

    def __init__(self, nodes: list[str], links: list[Link], failed: list[tuple[str, str]],
                 addresses: dict[str, tuple[IP, ...]] | None = None) -> None:
        self.nodes = nodes
        self.links = links
        self.failed = failed
        self.addresses: dict[str, tuple[IP, ...]] = {} if addresses is None else addresses

    def __setstate__(self, state: Any) -> None:
        own, slots = state if isinstance(state, tuple) else (state, None)  # a pair for a class with __slots__
        self.__dict__.update(own or {})
        # one saved with pickle by 0.3.0 has no addresses; a class of the program keeps its own member of that name
        if "addresses" not in self.__dict__ and not hasattr(type(self), "addresses"):
            self.addresses = {}
        for name, value in (slots or {}).items():
            setattr(self, name, value)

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

    def draw(self, path: str, title: str = "", ports: bool = True, addresses: bool = False,
             top: list[str] | None = None) -> Picture:
        """Draw the topology as a .png or an .svg, chosen by the file ending, and return it as a Picture for report().

        ports: write the port names; addresses: write the first IPv4 and the first IPv6 address in each box.
        top: the devices of the top row, such as ["core-sw1", "core-sw2"]. Without it the middle of the network
        stands on top. A dashed box is a device that was asked and failed."""
        from bogolang import drawing

        return drawing.draw(self, path, title, ports, addresses, top)

    def tree(self, root: str | None = None, ascii: bool = False) -> str:
        """The topology as a text tree, one line for one link, seen from one device. print() it, or keep it in a file.

        root: the device on the first line, as in .nodes. Without it, the device with the most links.
        ascii: write |- `- and -- in place of the box signs, and only ASCII signs.
        On a line the left port is on the device above, the right port on the device named. ? is a port not known.
        (*) after a name: the device is shown in full on another line. The parts of the network with no link to the
        root follow, each after an empty line. Topology.read() reads the text back. Addresses and .failed are not in it."""
        order = _devices(self)
        if not order:
            raise ValueError("tree: the topology holds no device. There is nothing to show.")
        if root is not None and root not in order:
            raise ValueError(f"'{root}' is not a node of this topology.")
        middle, last, bar, dash = ("|- ", "`- ", "|  ", "--") if ascii else ("├─ ", "└─ ", "│  ", "──")
        # per device its ends of links: the sort key of Y-14, the number of the link, its port, the other port, the other device
        ends: dict[str, list[tuple[Any, int, str, str, str]]] = {n: [] for n in order}
        for i, k in enumerate(self.links):
            k = _turned(k)
            for me, p, q, other in ((k.a, k.a_port, k.b_port, k.b), (k.b, k.b_port, k.a_port, k.a))[:1 + (k.a != k.b)]:
                ends[me].append(((_natural(p), _natural(other), _natural(q)), i, p, q, other))
        order.sort(key=lambda n: (n != root, -len(ends[n])))  # Y-17: a stable sort, so equal ones stay by name
        out: list[str] = []
        done: set[int] = set()  # the links written
        under: dict[str, list[tuple[str, str, str, bool]]] = {}  # per device met: its lines, True on the one that shows the other in full

        def lines(bars: str, n: str) -> list[tuple[str, bool, tuple[str, str, str, bool]]]:
            """The lines under a device, the last one first: the bars at the left, whether it is the last line, the line."""
            return [(bars, i == 0, x) for i, x in enumerate(reversed(under[n]))]

        for top in order:
            if top in under:
                continue
            under[top] = []
            todo = deque([top])
            while todo:  # Y-13: breadth first
                here = todo.popleft()
                for _, i, p, q, other in sorted(ends[here]):
                    if i not in done:
                        done.add(i)
                        under[here].append((p, q, other, other not in under))
                        if other not in under:
                            under[other] = []
                            todo.append(other)
            out += ["", _written(top, ascii)] if out else [_written(top, ascii)]
            stack = lines("", top)  # no recursion (Y-26)
            while stack:
                bars, end, (p, q, other, full) = stack.pop()
                out.append(f"{bars}{last if end else middle}{_written_port(p, ascii)} {dash} "
                           f"{_written_port(q, ascii)}  {_written(other, ascii)}{'' if full else ' (*)'}")
                if full:
                    stack += lines(bars + ("   " if end else bar), other)
        return "\n".join(out)

    @staticmethod
    def read(text: str) -> Topology:
        """Read a text that .tree() wrote, or that you wrote in the same form, such as a plan of the network.

        It takes the text, not a path: Topology.read(Path("plan.txt").read_text()). Lines that start with # are
        comments. A line that does not fit is an error with its number: nothing is guessed."""
        def wrong(n: int, sentence: str) -> NoReturn:
            raise ValueError(f"Topology.read, line {n}: {sentence}")

        def name(word: str, port: bool = False) -> str | None:
            """The name a word stands for, "" for a port ?, None when it is not a name."""
            if port and word == "?":
                return ""
            if not word.startswith('"'):
                return word if _bare(word) else None
            try:
                return str(json.loads(word)) if word.isprintable() else None
            except ValueError:
                return None

        def close(depth: int) -> None:  # Y-42: a line deeper than this one, still open, had to be a last line
            for _, _, end, m in path[depth + 1:]:
                if not end:
                    wrong(m, "this line has the sign of a middle line (|-), but no more link of the same device follows. "
                             "Write the sign of a last line (`-). Or lines are missing after it.")

        indent: str | None = None
        empty = False  # an empty line since the last device or link
        full: dict[str, int] = {}  # each device shown in full, and its line
        marked: list[tuple[int, str]] = []  # the names with (*)
        links: list[Link] = []
        path: list[tuple[str, bool, bool, int]] = []  # by depth, the line above: its device, (*), a last line, its number
        for n, raw in enumerate(text.removeprefix("\ufeff").split("\n"), 1):
            raw = raw.removesuffix("\r")
            line = raw.rstrip(" \t")
            start = line.lstrip(" \t")
            if start.startswith("#"):
                continue
            if not line:
                empty = True
                continue
            shown = ascii(raw[:80])
            if indent is None:
                indent = line[:len(line) - len(start)]
            if not line.startswith(indent):
                wrong(n, f"this line starts further left than the first device, or with other spaces: {shown}. "
                         "Give every line the same indentation.")
            line = line[len(indent):]
            m = _BRANCH.fullmatch(line)
            rest = m[3] if m else line
            words: list[str] = []
            at = 0
            while w := _WORD.match(rest, at):
                words.append(w[1])
                at = w.end()
            star = len(words) == 5 and words[4] == "(*)"
            if m:
                fits = (len(words) == 4 or star) and words[1] in ("──", "--")
                names = [name(words[0], True), name(words[2], True), name(words[3])] if fits else [None]
            else:
                names = [name(words[0])] if len(words) == 1 else [None]
            known = [x for x in names if x is not None]
            if at < len(rest) or len(known) < len(names):
                wrong(n, f"this line cannot be read: {shown}. A link is written as  |- Gi1/0/1 -- Gi1/0/49  access-sw2  and "
                         "a device that starts a tree as its name alone. A name with a space or a sign such as \" stands "
                         "in double quotes.")
            device = known[-1]
            depth = 0
            if m:
                if path and empty:
                    wrong(n, f"an empty line stands before this branch: {shown}. An empty line ends a tree, and the next tree "
                             "starts with a device alone. Take the empty line away, or write the missing device.")
                depth = len(m[1]) // 3 + 1
                if depth > len(path):
                    wrong(n, f"no device above holds this branch: {shown}. A branch stands three signs to the right of the "
                             "branch of its device.")
                if any((m[1][3 * i - 3] == " ") != path[i][2] for i in range(1, depth)):
                    wrong(n, f"the bars at the left do not fit the lines above: {shown}. Under a middle line (|-) stands a "
                             "bar, under a last line (`-) three spaces. Or a line is missing above.")
            close(depth)
            if m:
                if depth < len(path) and path[depth][2]:
                    wrong(path[depth][3], f"this line has the sign of a last line (`-), but line {n} is one more link of the same "
                                          "device. Write the sign of a middle line (|-) on line "
                                          f"{path[depth][3]}, and bars under it. Or a line is missing between the two.")
                above, dead = path[depth - 1][:2]
                if dead:
                    wrong(n, f"the line above it marks {json.dumps(above)} with (*), so no link can hang there. Write it where "
                             f"{json.dumps(above)} stands without (*).")
                ends = sorted([(above, known[0]), (device, known[1])])  # as topology() turns a link
                links.append(Link(*ends[0], *ends[1]))
            if star:
                marked.append((n, device))
            elif device in full:
                wrong(n, f"{json.dumps(device)} is already shown in full on line {full[device]}. Write (*) after it here.")
            else:
                full[device] = n
            path[depth:] = [(device, star, not m or m[2] in ("└─", "`-"), n)]
            empty = False
        close(0)
        for n, device in marked:
            if device not in full:
                wrong(n, f"{json.dumps(device)} (*) stands nowhere in full. Is the name right? Else take (*) away on one of "
                         "its lines.")
        if not full:
            raise ValueError("Topology.read: this text holds no device.")
        return Topology(sorted(full), sorted(links), [])

    def __repr__(self) -> str:
        return f"Topology({len(self.nodes)} nodes, {len(self.links)} links, {len(self.failed)} failed)"


@dataclass(eq=False, repr=False)
class TopologyDiff:
    """What compare(before, after) found between two topologies. bool(d) is True when anything differs, or when a
    device of either side could not be read; print() shows + - ~ ? lines.

    links_added, links_removed: the links only in after, or only in before
    links_changed: (before, after) pairs of a link that has another port at one end
    links_not_read: the links of one side only that join a device in .failed: nobody can say more
    nodes_added, nodes_removed: the devices only in after, or only in before
    failed_before, failed_after: .failed of the two topologies"""

    links_added: list[Link]
    links_removed: list[Link]
    links_changed: list[tuple[Link, Link]]
    links_not_read: list[Link]
    nodes_added: list[str]
    nodes_removed: list[str]
    failed_before: list[tuple[str, str]]
    failed_after: list[tuple[str, str]]
    _notes: dict[Link, str] = field(default_factory=dict, init=False)  # what is known of each link of links_not_read

    def __bool__(self) -> bool:
        return bool(self.links_added or self.links_removed or self.links_changed or self.links_not_read
                    or self.nodes_added or self.nodes_removed or self.failed_before or self.failed_after)

    def __str__(self) -> str:
        out: list[str] = []

        def section(title: str, lines: list[str]) -> None:
            if lines:
                out.extend([title, *(f"  {x}" for x in lines)])

        section("Links", [f"+ {_link_text(k)}" for k in self.links_added]
                + [f"- {_link_text(k)}" for k in self.links_removed]
                + [f"~ {_link_text(a)}, now {_link_text(b)}" for a, b in self.links_changed]
                + [f"? {_link_text(k)}{self._notes.get(k, '')}" for k in self.links_not_read])  # one made by a program has no notes
        section("Devices", [f"+ {_written(n)}" for n in self.nodes_added] + [f"- {_written(n)}" for n in self.nodes_removed])
        section("Not read", [f"{side}: {_written(n)}: {' / '.join(reason.splitlines())}"
                             for side, failed in (("before", self.failed_before), ("after", self.failed_after))
                             for n, reason in failed])
        return "\n".join(out) or "No difference."

    def __repr__(self) -> str:
        return f"TopologyDiff({'changes' if self else 'no difference'})"


def _link_text(k: Link) -> str:
    k = _turned(k)
    return f"{_written(k.a)} {_written_port(k.a_port)} -- {_written(k.b)} {_written_port(k.b_port)}"


def _is_address(name: str) -> bool:
    try:
        return _ip(name) is not None or bool(MAC(name))
    except ValueError:
        return False


def _compare(a: Topology, b: Topology) -> TopologyDiff:
    """compare() of two topologies: the five steps of DESIGN.md 91.27 Y-46."""
    # 1. the devices: to the letter, then by _fits when each fits one device only of the whole other side
    of_a, of_b = _devices(a), _devices(b)
    only_a, only_b = [n for n in of_a if n not in {*of_b}], [n for n in of_b if n not in {*of_a}]

    fit_a, fit_b = _fitting(only_a, of_b), _fitting(only_b, of_a)
    # per name of b that is spelled otherwise in a: its name in a
    same = {ys[0]: x for x, ys in fit_a.items() if len(ys) == 1 and fit_b.get(ys[0]) == [x]}

    def ends(k: Link) -> tuple[tuple[str, str], ...]:
        return tuple(sorted([(same.get(k.a, k.a), _port(k.a_port)), (same.get(k.b, k.b), _port(k.b_port))]))

    # 2. equal links are taken away, counted
    def left(mine: list[Link], theirs: list[Link]) -> list[Link]:
        count, out = Counter(ends(k) for k in theirs), []
        for k in sorted(mine, key=lambda k: [_natural(x) for x in (*_turned(k), *k)]):  # Y-38
            if count[ends(k)]:
                count[ends(k)] -= 1
            else:
                out.append(k)
        return out

    gone, new = left(a.links, b.links), left(b.links, a.links)

    # 3. the links of a device that failed on either side: a failed name stands for every device it fits (Y-35)
    def missed(n: str, t: Topology) -> bool:
        return any(same.get(n, n) == same.get(x, x) or _fits(n, x) for x, _ in t.failed)

    unread: list[Link] = []
    notes: dict[Link, str] = {}  # a link spelled the same on both sides is equal, so it is never here from both
    for side, links in (("before", gone), ("after", new)):
        for k in links:
            note = "".join(f" Not read {when}: {', '.join(bad)}." for when, t in (("before", a), ("after", b))
                           if (bad := [_written(n) for n in dict.fromkeys(_turned(k)[::2]) if missed(n, t)]))
            if note:
                unread.append(k)
                notes[k] = f": seen {side} only.{note}"
    gone, new = [k for k in gone if k not in notes], [k for k in new if k not in notes]

    # 4. a changed port: the same two devices, one end in common, and no other partner possible (Y-37)
    between: dict[tuple[str, ...], list[int]] = {}
    for j, k in enumerate(new):
        between.setdefault(tuple(n for n, _ in ends(k)), []).append(j)
    could: list[list[int]] = []  # per link of gone: the links of new it could be
    for k in gone:
        mine = Counter(e for e in ends(k) if e[1])
        could.append([j for j in between.get(tuple(n for n, _ in ends(k)), [])
                      if (mine & Counter(ends(new[j]))).total() == 1])
    times = Counter(j for js in could for j in js)
    pair = {i: js[0] for i, js in enumerate(could) if len(js) == 1 and times[js[0]] == 1}

    # 5. the rest; a device that only a link of links_not_read shows is not named as added or removed
    paired, met = set(pair.values()), {n for k in unread for n in (k.a, k.b)}
    found = TopologyDiff([k for j, k in enumerate(new) if j not in paired], [k for i, k in enumerate(gone) if i not in pair],
                         [(gone[i], new[j]) for i, j in pair.items()], unread,
                         [n for n in only_b if n not in same and n not in met],
                         [n for n in only_a if n not in same.values() and n not in met], [*a.failed], [*b.failed])
    found._notes = notes
    return found


def _one(d: Device) -> list[Neighbor] | str:
    try:
        found, blind = _neighbors(d)
    except Exception as e:
        return str(e) or type(e).__name__
    return "the neighbour answers could not be read" if blind else found


def _full(n: Neighbor) -> str:
    return n._also or n.name


def _names(devices: list[Device], results: list[list[Neighbor] | str]) -> dict[str, str]:
    """Per name of the list, and per _full() name of an entry, the name of its device in .nodes (91.28)."""
    apart: dict[str, set[str]] = {}  # TN-5: a listed device is no other name that it hears, but over a loop cable
    for d, res in zip(devices, results):
        if isinstance(res, list):
            own = {n._local_id: n.local_port.short for n in res if n._local_id}
            cables: dict[str, set[tuple[str, str]]] = {}
            for n in res:
                cables.setdefault(_form(_full(n)), set()).add((n.local_port.short, own.get(n._remote_id) or _port(n.port)))
            for x, ports in cables.items():
                if x != _form(d.name) and any(p == q or (q, p) not in ports for p, q in ports):
                    apart.setdefault(_form(d.name), set()).add(x)
                    apart.setdefault(x, set()).add(_form(d.name))
    seen = [n for res in results if isinstance(res, list) for n in res]
    given: dict[str, set[IP]] = {}  # per form in the list its ip; per form heard what is announced for that very form
    for d in devices:
        given.setdefault(_form(d.name), set()).add(d.ip)
    heard: dict[str, set[IP]] = {}
    for n in seen:
        heard.setdefault(_form(_full(n)), set()).update(a for a in (n.ip, *n.addresses) if a is not None)
    ips = {x: {a for a in own_ips | heard.get(x, set()) if _usable(a)} for x, own_ips in given.items()}
    two: dict[str, set[str]] = {}  # TN-4: also an address and its beginning, which a longer name could join
    for y in ips:
        for m in re.finditer(r"\.", y):
            if (x := y[:m.start()]) in ips and not ips[x] & ips[y]:
                two.setdefault(x, set(apart.get(x, ()))).add(y)
    of, doubt = _groups({_form(x) for x in (*(d.name for d in devices), *(n.name for n in seen), *map(_full, seen))}, apart | two)
    listed: dict[str, list[Device]] = {}
    for d in devices:
        listed.setdefault(of[_form(d.name)], []).append(d)
    told: dict[str, set[IP]] = {}
    for x, said_ips in heard.items():
        told.setdefault(of[x], set()).update(said_ips)
    first: dict[str, list[str]] = {}
    for x in told.keys() - listed.keys():
        if not _is_address(x):
            first.setdefault(x.split(".")[0], []).append(x)
    gaps = {(of[x], of[y]) for x, ys in apart.items() for y in ys}
    near: dict[str, list[str]] = {}
    wish: dict[str, str] = {}
    for k in listed:  # TN-6: the address decides
        if not _is_address(k) and (k not in told or k in doubt):
            near[k] = [x for x in first.get(k.split(".")[0], []) if (k, x) not in gaps]
            mine = [x for x in near[k] if any(_usable(d.ip) and d.ip in told[x] for d in listed[k])]
            if len(mine) == 1:
                wish[k] = mine[0]
    # of two devices that hear each other and claim one name, neither takes it
    moved = {k: x for k, x in wish.items() if not any(wish[y] == x and (k, y) in gaps for y in wish)}
    whole: dict[str, str] = {}  # the longest form of a device that TN-6 made out of two: it orders the pairs of TN-7
    for k, x in moved.items():
        whole[x] = min(whole.get(x, x), k, key=lambda f: (-len(f), _natural(f)))
    of = {x: whole.get(moved.get(k, k), k) for x, k in of.items()}
    known = {of[_form(d.name)]: d.name for d in devices}
    for res in results:  # a name outside the inventory keeps its first spelling in sorted order
        for n in sorted(res, key=lambda n: n.name) if isinstance(res, list) else []:
            k = of[_form(_full(n))]
            known.setdefault(k, n.name if of[_form(n.name)] == k else n._also)
    said = {_form(_full(n)).partition(".")[2] for n in seen}
    ours = {x.partition(".")[2] for x in ips if "." in x}  # a short name is in no domain
    pairs = {(k, x) for k, xs in near.items() if k not in moved for x in xs if x not in moved.values()
             and (k in doubt or k.partition(".")[2] not in said or x.partition(".")[2] not in ours)}
    in_list = {of[x] for x in given}
    for x, y in ((x, y) for x, ys in apart.items() if x in given for y in ys):  # an echo, or a twin with the same address
        i, j = of[x], of[y]
        if x.split(".")[0] == y.split(".")[0] and not _is_address(x) and not _is_address(y) \
                and any(_usable(a) and a in heard.get(y, ()) for a in given[x]):
            pairs.add((j, i) if j in in_list and _natural(j) < _natural(i) else (i, j))
    if pairs:  # TN-7: one line for the whole call, and one write
        k, x = min(pairs, key=lambda p: (_natural(p[0]), _natural(p[1])))
        more = "" if len(pairs) == 1 else " 1 more pair is like this." if len(pairs) == 2 else f" {len(pairs) - 1} more pairs are like this."
        print(f"topology(): {known[k]!r} and {known[x]!r} may be one device. Nothing in the answers shows that they are, "
              f"so they are kept as two.{more}\n", end="", file=sys.stderr)
    return {x: known[of[_form(x)]] for x in (*(d.name for d in devices), *map(_full, seen))}


def _known_addresses(devices: list[Device], results: list[list[Neighbor] | str], known: dict[str, str],
                     nodes: list[str]) -> dict[str, tuple[IP, ...]]:
    """Topology.addresses (DESIGN.md 91.26, 6-15 and 6-52). The order of the device list changes nothing."""
    found: dict[str, dict[IP, None]] = {n: {} for n in nodes}
    order = sorted(zip(devices, results), key=lambda dr: _natural(dr[0].name))
    for d, _ in sorted(order, key=lambda dr: dr[0].name != known[dr[0].name]):  # the spelling of nodes first
        found[known[d.name]][d.ip] = None
    for _, res in order:
        for n in res if isinstance(res, list) else []:
            found[known[_full(n)]].update(dict.fromkeys(a for a in (n.ip, *n.addresses) if a is not None))
    return {n: tuple(ips) for n, ips in found.items()}


def topology(devices: list[Device], parallel: int = 10) -> Topology:
    """Read the neighbours of every device, `parallel` at a time. A device that fails goes to .failed."""
    if isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        raise ValueError(f"parallel needs a whole number of 1 or more, not {parallel!r}")
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        results = list(pool.map(_one, devices))  # in the order of the list
    known = _names(devices, results)
    failed: list[tuple[str, str]] = []
    seen: list[tuple[str, Intf, str, str]] = []  # (local device, local port, neighbour, its port as announced)
    # a port announced as a number: its name is what the device at the other end calls that number
    numbers = {(known[d.name], n._local_id): n.local_port.short
               for d, res in zip(devices, results) if isinstance(res, list) for n in res if n._local_id}
    for d, res in zip(devices, results):
        if isinstance(res, str):
            failed.append((d.name, res))
        else:
            seen += [(d.name, n.local_port, known[_full(n)],
                      numbers.get((known[_full(n)], n._remote_id), n.port) if n._remote_id else n.port) for n in res]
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
    nodes = sorted(set(known.values()))
    return Topology(nodes, sorted(set(links)), failed, _known_addresses(devices, results, known, nodes))
