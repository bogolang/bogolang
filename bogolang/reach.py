"""Reach and lookup commands: ping, tcping, trace, resolve, scan, vendor, now (DESIGN.md 5.1).

ping, ping_all, scan and trace send Bogolang's own probes, through icmp.py (DESIGN.md 58, 59).
The ping command of the system is used only on a Linux whose ping setting is closed. Its
output, and a saved answer of the old form, is read by the shape of the numbers, never by
the words, so any language of the system works.
"""
from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import TracebackType
from typing import Protocol, overload

from bogolang import clock, icmp
from bogolang.net import IP, MAC, Net
from bogolang.units import Duration, Percent, Size

__all__ = ["ping", "ping_all", "tcping", "trace", "resolve", "scan", "vendor", "now", "PingResult", "Hop", "Trace",
           "Moment"]


class HasIP(Protocol):
    """Anything with an address, such as a Device."""

    @property
    def ip(self) -> IP: ...


Host = IP | str | HasIP


def _host_ip(host: Host) -> IP:
    return _host_ips(host)[0]


def _host_ips(host: Host) -> list[IP]:
    """Every address of a host name, in the system's order; the one address of any other host."""
    if isinstance(host, IP):
        return [host]
    if isinstance(host, str):
        try:
            return [IP(host)]  # an address written as text needs no lookup
        except ValueError:
            pass
        found = resolve(host)
        if not found:
            raise ValueError(f"the host name '{host}' does not resolve. Check the spelling or give an IP address.")
        return found
    return [host.ip]


def _ms(lt: str, number: str) -> Duration:
    # Windows writes <1ms for a reply under one millisecond; its own statistics count it as 0ms.
    return Duration(0 if lt else float(number), "ms")


def _run(cmd: list[str], seconds: float) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=seconds)
    except FileNotFoundError:
        raise RuntimeError(f"the system tool '{cmd[0]}' was not found. Install it or add it to the PATH.") from None
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode(errors="replace")
    said = out.stderr.decode(errors="replace").strip()
    # ponytail: "could not run" is told from "no answer" by an empty output with nothing said, or a
    # refusal of the socket; a tool that says it another way is still read as no answer
    if out.returncode and not out.stdout.strip() and (not said or "permi" in said.lower()):  # not permitted, permission denied
        raise RuntimeError(f"the system tool '{cmd[0]}' could not run here (it ended with code {out.returncode}"
                           + (f": {said.splitlines()[0]}" if said else "") + "). No packet was sent, so nothing is "
                           "known about the target. On Linux, open the ping setting of the system: see the page install.")
    # Only the digits matter, and they survive any code page.
    return out.stdout.decode(errors="replace")


# ---------------------------------------------------------------- saved answers (DESIGN.md 42)
#
# With BOGO_REPLAY set nothing is contacted: each answer is read from
# <folder>/reach/<command>_<target>.txt. BOGO_SAVE_REPLAY writes those files.

def _answer_file(folder: str, kind: str, key: str) -> Path:
    return Path(folder) / "reach" / f"{kind}_{re.sub(r'[^A-Za-z0-9.-]+', '_', key)}.txt"


def _saved(kind: str, key: str) -> str | None:
    """In a replay: the saved answer, or an error that names the file. Otherwise None."""
    replay = os.environ.get("BOGO_REPLAY")
    if not replay:
        return None
    f = _answer_file(replay, kind, key)
    if not f.is_file():
        raise RuntimeError(f"Replay mode has no saved answer for {kind} {key}. The file needed is {f}.")
    return f.read_text(encoding="utf-8")


def _save(kind: str, key: str, text: str) -> None:
    save = os.environ.get("BOGO_SAVE_REPLAY")
    if save:
        f = _answer_file(save, kind, key)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


def _damaged(kind: str, key: str) -> RuntimeError:
    return RuntimeError(f"The saved answer for {kind} {key} is damaged. Save it again with --save-replay.")


class _Recorded:
    """One line in the run record for one reach command (DESIGN.md 43). An error that leaves
    the block is written as the reason; a command that worked but found nothing says so with no()."""

    def __init__(self, target: object, command: str) -> None:
        self.target, self.command, self.reason = str(target), command, ""

    def no(self, reason: str) -> None:
        self.reason = reason

    def __enter__(self) -> _Recorded:
        self.start, self.t0 = clock.now_utc(), time.monotonic()
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 tb: TracebackType | None) -> None:
        from bogolang import device  # here: device is heavy, and most programs that ping open no session

        reason = str(error) if error is not None else self.reason
        device._RECORD.append(device.RecordEntry(self.target, self.command, self.start,
                                                 time.monotonic() - self.t0, not reason, reason))


# ---------------------------------------------------------------- ping (DESIGN.md 58)

class PingResult:
    """What came back from a ping. bool(result) is True when at least one reply came back."""

    __slots__ = ("sent", "received", "loss", "min", "avg", "max", "host", "jitter", "times", "reason")

    def __init__(self, sent: int, received: int, loss: Percent,
                 min: Duration | None, avg: Duration | None, max: Duration | None,
                 host: IP | None = None, jitter: Duration | None = None, times: list[Duration] | None = None,
                 reason: str = "") -> None:
        self.sent = sent
        self.received = received
        self.loss = loss
        self.min = min
        self.avg = avg
        self.max = max
        self.host = host          # the address that was pinged
        self.jitter = jitter      # the average change between one answer time and the next
        self.times = times if times is not None else []  # the time of each answer, in order
        self.reason = reason      # why packets were lost, when the path or the system said why

    @property
    def ok(self) -> bool:
        """True when at least one reply came back."""
        return self.received > 0

    def __bool__(self) -> bool:
        return self.ok

    def __str__(self) -> str:
        text = f"{self.sent} sent, {self.received} received, {self.loss.value:g}% loss"
        if self.min is not None and self.avg is not None and self.max is not None:
            text += f", min/avg/max {self.min}/{self.avg}/{self.max}"
        if self.jitter is not None:
            text += f", jitter {self.jitter}"
        if self.reason:
            text += f" ({self.reason})"
        return text

    def __repr__(self) -> str:
        return f"PingResult({self})"


def _ping_cmd(ip: IP, count: int, timeout: Duration) -> list[str]:
    # Linux only: on Windows icmp.available() is always True, so our own ping is always used.
    return ["ping", "-c", str(count), "-W", str(max(1, math.ceil(timeout.to("s")))), str(ip)]


def _parse_ping(text: str, sent: int) -> PingResult:
    """The text of the system's ping: a saved answer of the old form, and the Linux that refuses our own ping."""
    loss: float | None = None
    received: int | None = None
    for line in text.splitlines():
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", line)
        if m:  # the statistics line: Windows "(0% loss)" or "(perte 0%)", Linux "0% packet loss"
            loss = float(m[1])
            counts = re.findall(r"\d+", re.sub(r"[\d.]+\s*%", " ", line))
            if len(counts) >= 2:
                sent, received = int(counts[0]), int(counts[1])
            break
    times: list[Duration] = []
    linux = re.search(r"=\s*([\d.]+)/([\d.]+)/([\d.]+)(?:/[\d.]+)?\s*ms", text)
    if linux:  # min/avg/max/mdev
        times = [Duration(float(linux[i]), "ms") for i in (1, 2, 3)]
    else:
        for line in text.splitlines():
            found = re.findall(r"(<)?(\d+(?:\.\d+)?)\s*ms\b", line)
            if len(found) == 3:  # Windows: minimum, maximum, average
                lo, hi, mean = (_ms(a, b) for a, b in found)
                times = [lo, mean, hi]
    if not times:
        # No round trip time means nothing really came back (Windows counts "unreachable" as a reply).
        return PingResult(sent, 0, Percent(100, "pct"), None, None, None)
    if received is None:
        received = round(sent * (1 - (loss or 0) / 100))
    if loss is None:
        loss = 100 * (sent - received) / sent if sent else 0.0
    # the time of each answer: its line holds "ttl" in every language, and "=2ms", "<1ms" or "=0.045 ms"
    each = [_ms("<" if m[1] == "<" else "", m[2]) for line in text.splitlines() if "ttl" in line.lower()
            for m in [re.search(r"([=<])\s*(\d+(?:\.\d+)?)\s*ms\b", line)] if m]
    result = PingResult(sent, received, Percent(loss, "pct"), times[0], times[1], times[2])
    if len(each) == received:
        result.times = each
        if len(each) > 1:
            ms = [d.to("ms") for d in each]
            result.jitter = Duration(sum(abs(a - b) for a, b in zip(ms[1:], ms)) / (len(ms) - 1), "ms")
    return result


def _ping_text(ip: IP, count: int, timeout: Duration) -> str:
    return _run(_ping_cmd(ip, count, timeout), count * (timeout.to("s") + 1) + 5)


def _why(probes: list[icmp.Probe]) -> str:
    """Why packets were lost, when something said why."""
    for q in probes:
        if q.kind == "too_big":
            limit = f" The path takes {q.limit} bytes." if q.limit else ""
            return "the packet is too large for the path and may not be split." + limit
    for q in probes:
        if q.kind == "error":
            return f"the system refused to send: {q.detail}"
    for q in probes:
        if q.kind == "unreachable":
            return f"{q.who or 'a router'} answered that the host cannot be reached"
    for q in probes:
        if q.kind == "ttl":
            return f"the hop limit ended at {q.who or 'a router'}"
    return ""


def _loss(sent: int, received: int) -> Percent:
    """The loss to one decimal. A loss that is not zero is never shown as zero, and one that is
    not total never as 100 (DESIGN.md 62)."""
    exact = 100 * (sent - received) / sent if sent else 0.0
    shown = round(exact, 1)
    return Percent(exact if shown in (0.0, 100.0) else shown, "pct")


def _result(ip: IP, sent: int, times_ms: list[float | None], reason: str = "") -> PingResult:
    got = [x for x in times_ms if x is not None]
    if not got:
        return PingResult(sent, 0, Percent(100, "pct"), None, None, None, ip, None, [], reason)
    jitter = sum(abs(a - b) for a, b in zip(got[1:], got)) / (len(got) - 1) if len(got) > 1 else None
    return PingResult(sent, len(got), _loss(sent, len(got)),
                      Duration(min(got), "ms"), Duration(sum(got) / len(got), "ms"), Duration(max(got), "ms"),
                      ip, None if jitter is None else Duration(jitter, "ms"), [Duration(x, "ms") for x in got], reason)


def _from_saved(ip: IP, text: str, count: int) -> PingResult:
    """A saved answer: the numbers as JSON (DESIGN.md 58.5), or the text of a system ping (the old form)."""
    if not text.lstrip().startswith("{"):
        if not re.search(r"\d\s*%", text):  # every system ping ends with its loss in per cent
            raise _damaged("ping", str(ip))
        old = _parse_ping(text, count)
        old.host = ip
        return old
    try:
        d = json.loads(text)
        times = [None if x is None else float(x) for x in d["times_ms"]]
        return _result(ip, int(d["sent"]), times, str(d.get("reason", "")))
    except (ValueError, KeyError, TypeError):
        raise _damaged("ping", str(ip)) from None


_said_fallback = False


def _probe_many(ips: list[IP], count: int, interval: Duration, timeout: Duration, size: int, ttl: int,
                dont_fragment: bool, dscp: int, source: IP | None) -> dict[IP, list[icmp.Probe]] | None:
    """Our own echo packets to all these addresses at once. None on a Linux that refuses them to this user."""
    global _said_fallback
    if not icmp.available():
        if not _said_fallback:
            _said_fallback = True
            print("bogo: this system does not allow Bogolang's own ping to this user, so the ping command of the "
                  "system is used.\n      To allow it, an administrator runs once: "
                  "sudo sysctl -w net.ipv4.ping_group_range=\"0 2147483647\"", file=sys.stderr)
        return None
    found: dict[IP, list[icmp.Probe]] = {}
    for i in range(0, len(ips), 1024):  # not more at once: a wide scan must not leave as one burst
        part = ips[i:i + 1024]
        got = icmp.echo_many([str(ip) for ip in part], count, interval.to("s"), timeout.to("s"), size, ttl,
                             dont_fragment, dscp, None if source is None else str(source))
        found.update({ip: got[str(ip)] for ip in part})
    return found


def _system_ping(ip: IP, count: int, timeout: Duration) -> PingResult:
    r = _parse_ping(_ping_text(ip, count, timeout), count)
    r.host = ip
    return r


def _check_ping(count: int, timeout: Duration, size: Size, interval: Duration, ttl: int, dscp: int,
                ips: list[IP]) -> int:
    if count < 1:
        raise ValueError(f"count must be 1 or more, got {count}.")
    nbytes = size.to("B")
    if nbytes != int(nbytes) or not 0 <= nbytes <= 65500:
        raise ValueError(f"size must be a whole number of bytes from 0 to 65500, got {nbytes:.10g} B.")
    if interval.to("ms") < 10:
        raise ValueError(f"interval must be 10ms or more, got {interval}.")
    if timeout.to("ms") <= 0:
        raise ValueError(f"timeout must be more than zero, got {timeout}.")
    if not 1 <= ttl <= 255:
        raise ValueError(f"ttl must be from 1 to 255, got {ttl}.")
    if not 0 <= dscp <= 63:
        raise ValueError(f"{dscp} is not a DSCP value. A DSCP value is from 0 to 63.")
    if dscp:
        why = icmp.dscp_refused("ping", any(ip.version == 6 for ip in ips))
        if why:
            raise ValueError(why)
    return int(nbytes)


def _ping_many(ips: list[IP], count: int, timeout: Duration, size: Size, interval: Duration, ttl: int,
               source: IP | None, dont_fragment: bool, dscp: int) -> list[PingResult]:
    nbytes = _check_ping(count, timeout, size, interval, ttl, dscp, ips)
    results: dict[IP, PingResult] = {}
    with ExitStack() as stack:
        recs = {ip: stack.enter_context(_Recorded(ip, "ping")) for ip in dict.fromkeys(ips)}
        live: list[IP] = []
        for ip in recs:
            text = _saved("ping", str(ip))
            if text is None:
                live.append(ip)
            else:
                results[ip] = _from_saved(ip, text, count)
        if live:
            probes = _probe_many(live, count, interval, timeout, nbytes, ttl, dont_fragment, dscp, source)
            if probes is None:  # the ping command of the system, as before
                with ThreadPoolExecutor(max_workers=32) as pool:
                    results.update(zip(live, pool.map(lambda ip: _system_ping(ip, count, timeout), live)))
                for ip in live:  # the system's ping gives no time per packet: its average stands for each
                    r = results[ip]
                    each: list[float | None] = [d.to("ms") for d in r.times]
                    if not each and r.avg is not None:
                        each = [r.avg.to("ms")] * r.received
                    _save("ping", str(ip), json.dumps({"sent": r.sent, "reason": "",
                                                       "times_ms": each + [None] * (r.sent - len(each))}) + "\n")
            else:
                for ip in live:
                    times = [q.ms if q.kind == "reply" else None for q in probes[ip]]
                    reason = _why(probes[ip])
                    results[ip] = _result(ip, count, times, reason)
                    _save("ping", str(ip), json.dumps({"sent": count, "times_ms": times, "reason": reason}) + "\n")
        for ip, rec in recs.items():
            if not results[ip].ok:
                rec.no(results[ip].reason or "no reply")
    return [results[ip] for ip in ips]


def ping(host: Host, count: int = 5, timeout: Duration = Duration(2, "s"), size: Size = Size(56, "B"),
         interval: Duration = Duration(1, "s"), ttl: int = 64, source: IP | None = None,
         dont_fragment: bool = False, dscp: int = 0) -> PingResult:
    """Ping a host with Bogolang's own packets. A host that does not answer gives ok False.
    size is the data in each packet; with dont_fragment a packet too large for the path is not split
    and counts as lost, and .reason says why."""
    return _ping_many([_ping_ip(host, source)], count, timeout, size, interval, ttl, source, dont_fragment, dscp)[0]


def ping_all(hosts: Sequence[Host], count: int = 3, timeout: Duration = Duration(2, "s"), size: Size = Size(56, "B"),
             interval: Duration = Duration(200, "ms"), ttl: int = 64, source: IP | None = None,
             dont_fragment: bool = False, dscp: int = 0) -> list[PingResult]:
    """Ping many hosts at the same time, from one process. The results come in the order of hosts."""
    return _ping_many([_ping_ip(h, source) for h in hosts], count, timeout, size, interval, ttl, source,
                      dont_fragment, dscp)


def _ping_ip(host: Host, source: IP | None) -> IP:
    """The address pinged: the first of the host, or with a source the first of the source's family. M30 when
    the host has none, before anything is sent (DESIGN.md 91.2 1h-6)."""
    ips = _host_ips(host)
    if source is None:
        return ips[0]
    for ip in ips:
        if ip.version == source.version:
            return ip
    v, named = source.version, host if isinstance(host, str) else ips[0]
    raise ValueError(f"ping: the source {source} is an IPv{v} address and the host {named} has no IPv{v} address. "
                     "Give a source of the same family as the host.")


def _opens(ip: IP, port: int, timeout: Duration) -> bool:
    try:
        with socket.create_connection((str(ip), port), timeout=timeout.to("s")):
            return True
    except OSError:
        return False


def tcping(host: Host, port: int, timeout: Duration = Duration(2, "s")) -> bool:
    """True when a TCP connection to the port opens. Works where ICMP is blocked.
    A host name is tried at each of its addresses in turn, each with the full timeout, up to the first that
    opens; the run record says which addresses were tried and which one opened."""
    if not 1 <= port <= 65535:
        raise ValueError(f"port {port} is out of range. A TCP port is 1 to 65535.")
    if timeout.to("ms") <= 0:
        raise ValueError(f"timeout must be more than zero, got {timeout}.")
    ips = _host_ips(host)
    replay = os.environ.get("BOGO_REPLAY")
    if replay:  # only the addresses with a saved answer are tried (DESIGN.md 91.2 1h-2, D48)
        ips = [ip for ip in ips if _answer_file(replay, "tcping", f"{ip} port {port}").is_file()] or ips[:1]
    return any(_tcping(ip, port, timeout) for ip in ips)  # any() stops at the first that opens


def _tcping(ip: IP, port: int, timeout: Duration) -> bool:
    key = f"{ip} port {port}"
    with _Recorded(ip, f"tcping port {port}") as rec:
        text = _saved("tcping", key)
        if text is None:
            is_open = _opens(ip, port, timeout)
            _save("tcping", key, "open\n" if is_open else "closed\n")
        elif text.strip() not in ("open", "closed"):
            raise _damaged("tcping", key)
        else:
            is_open = text.strip() == "open"
        if not is_open:
            rec.no("the port did not open")
    return is_open


# ---------------------------------------------------------------- trace (DESIGN.md 58.3)

class Hop:
    """One step of a trace. ip and rtt are None for a hop that did not answer."""

    __slots__ = ("number", "ip", "rtt", "sent", "received", "loss", "min", "avg", "max", "ips")

    def __init__(self, number: int, ip: IP | None, rtt: Duration | None, sent: int = 1, received: int | None = None,
                 min: Duration | None = None, max: Duration | None = None, ips: list[IP] | None = None) -> None:
        self.number = number
        self.ip = ip              # the first router that answered at this hop
        self.rtt = rtt            # the average time; the same as avg
        self.sent = sent
        self.received = received if received is not None else (1 if rtt is not None else 0)
        self.loss = _loss(sent, self.received)
        self.avg = rtt
        self.min = min if min is not None else rtt
        self.max = max if max is not None else rtt
        self.ips = ips if ips is not None else ([ip] if ip is not None else [])  # every router that answered here

    def __str__(self) -> str:
        text = f"{self.number}  {self.ip or '*'}  {self.rtt if self.rtt is not None else '*'}"
        if self.sent > 1:
            text += f"  {self.loss.value:g}% loss"
        return text

    def __repr__(self) -> str:
        return f"Hop({self})"


class Trace(list[Hop]):
    """What trace() gives when it runs: the hops in order, as a list of Hop, and the address traced.

    host: the address traced; for a host name, the first address the system gave for it
    trace() is declared to give list[Hop], as in 0.3.0, so the check sees a list[Hop]. To read host,
    write Trace.of(t).host, or test isinstance(t, Trace) first.
    list(t) and a slice of t are plain lists of Hop, without host."""

    __slots__ = ("_host",)

    def __init__(self, hops: list[Hop], host: IP) -> None:
        super().__init__(hops)
        self._host = host

    @property
    def host(self) -> IP:
        """The address traced."""
        return self._host

    @staticmethod
    def of(hops: list[Hop]) -> Trace:
        """The same list as a Trace, to read its host. ValueError for a list that trace() did not give."""
        if isinstance(hops, Trace):  # DESIGN.md 91.9 H13
            return hops
        raise ValueError("Trace.of: this list of hops is not the one trace() gave, so it has no host. A slice, a "
                         "copy or a list made by hand is a plain list. Give the list that trace() returned.")


def _first_ip(words: list[str]) -> IP | None:
    for w in words:
        w = w.strip("()[],")
        try:
            ipaddress.ip_address(w)
        except ValueError:
            continue
        return IP(w)
    return None


def _parse_trace(text: str) -> list[Hop]:
    """The text of the system's tracert or traceroute: a saved answer of the old form. Each hop
    keeps all its probes: a time is an answer, a star is a probe that got none."""
    hops: list[Hop] = []
    for line in text.splitlines():
        m = re.match(r"\s*(\d+)\s+(.*)", line)
        if m is None:  # headers and footers start with a word
            continue
        probes: list[tuple[str, float | None]] = []
        who, first = "", ""
        for tok in re.finditer(r"(\*)|(<)?\s*(\d+(?:\.\d+)?)\s*ms\b|(\S+)", m[2]):
            if tok[1]:
                probes.append(("", None))
            elif tok[3]:
                probes.append((who, 0.0 if tok[2] else float(tok[3])))
            else:
                found = _first_ip([tok[4]])
                if found is not None:  # on Linux the router stands before its times, on Windows after them
                    who = str(found)
                    first = first or who
        probes = [(w or first, ms) if ms is not None else (w, ms) for w, ms in probes]
        hops.append(_hop(int(m[1]), probes or [(first, None)]))
    return hops


def _hop(number: int, probes: list[tuple[str, float | None]]) -> Hop:
    """A hop from its probes: (who answered or "", milliseconds or None)."""
    times = [ms for _, ms in probes if ms is not None]
    ips: list[IP] = []
    for who, _ in probes:
        if who and IP(who) not in ips:
            ips.append(IP(who))
    if not times:
        return Hop(number, ips[0] if ips else None, None, len(probes), 0, ips=ips)
    return Hop(number, ips[0] if ips else None, Duration(sum(times) / len(times), "ms"), len(probes), len(times),
               Duration(min(times), "ms"), Duration(max(times), "ms"), ips)


def _trace_probes(ip: IP, max_hops: int, probes: int, timeout: Duration, dscp: int) -> list[list[icmp.Probe]]:
    return icmp.trace_hops(str(ip), max_hops, probes, timeout.to("s"), dscp)


def trace(host: Host, max_hops: int = 30, probes: int = 3, timeout: Duration = Duration(2, "s"),
          dscp: int = 0) -> list[Hop]:
    """The path to a host, hop by hop, with Bogolang's own probes. It stops where the host answers.
    The result is a list of Hop. It is a Trace: Trace.of(result).host says which address was traced
    (the first address of a name)."""
    if not 1 <= max_hops <= 255:
        raise ValueError(f"max_hops must be from 1 to 255, got {max_hops}.")
    if not 1 <= probes <= 10:
        raise ValueError(f"probes must be from 1 to 10, got {probes}.")
    if timeout.to("ms") <= 0:
        raise ValueError(f"timeout must be more than zero, got {timeout}.")
    if not 0 <= dscp <= 63:
        raise ValueError(f"{dscp} is not a DSCP value. A DSCP value is from 0 to 63.")
    ip = _host_ip(host)
    if dscp and icmp.dscp_refused("trace", ip.version == 6):
        raise ValueError(icmp.dscp_refused("trace", ip.version == 6))
    with _Recorded(ip, "trace"):
        text = _saved("trace", str(ip))
        if text is not None and not text.lstrip().startswith("{"):
            old = _parse_trace(text)
            if not old:
                raise _damaged("trace", str(ip))
            return Trace(old, ip)
        if text is None:
            got = _trace_probes(ip, max_hops, probes, timeout, dscp)
            rows: list[list[tuple[str, float | None]]] = [
                [(q.who, q.ms if q.kind in ("reply", "ttl", "unreachable") and q.ms >= 0 else None) for q in hop]
                for hop in got]
            _save("trace", str(ip), json.dumps({"hops": [[[who, ms] for who, ms in row] for row in rows]}) + "\n")
        else:
            try:
                rows = [[(str(who), None if ms is None else float(ms)) for who, ms in row]
                        for row in json.loads(text)["hops"]]
            except (ValueError, KeyError, TypeError):
                raise _damaged("trace", str(ip)) from None
        return Trace([_hop(n, row) for n, row in enumerate(rows, 1)], ip)


# ---------------------------------------------------------------- resolve

@overload
def resolve(target: str) -> list[IP]: ...
@overload
def resolve(target: IP) -> str: ...
def resolve(target: str | IP) -> list[IP] | str:
    """A name gives its addresses (empty list when it does not exist). An IP gives its name (empty text when none)."""
    with _Recorded(target, "resolve") as rec:
        answer = _resolve(target)
        if not answer:
            rec.no("no name" if isinstance(target, IP) else "the name does not exist")
    return answer


def _resolve(target: str | IP) -> list[IP] | str:
    text = _saved("resolve", str(target))
    if isinstance(target, IP):
        if text is not None:
            return text.strip()
        try:
            name = socket.gethostbyaddr(str(target))[0]
        except OSError:
            name = ""
        name = "" if name == str(target) else name
        _save("resolve", str(target), name + "\n")
        return name
    found: list[IP] = []
    if text is not None:
        try:
            return [IP(word) for word in text.split()]
        except ValueError:
            raise _damaged("resolve", target) from None
    try:
        infos = socket.getaddrinfo(target, None)
    except OSError:
        infos = []
    for info in infos:
        ip = IP(str(info[4][0]).split("%")[0])  # drop an IPv6 scope such as %eth0
        if ip not in found:
            found.append(ip)
    _save("resolve", target, "".join(f"{ip}\n" for ip in found))
    return found


# ---------------------------------------------------------------- scan

def _answering(hosts: list[IP], port: int | None) -> list[IP]:
    """Live only, and saved as one answer for the whole scan, not one file per address."""
    two = Duration(2, "s")
    if port is None:
        # all the addresses at the same time, with our own packets (DESIGN.md 58.2)
        probes = _probe_many(hosts, 1, Duration(1, "s"), two, 56, 64, False, 0, None)
        if probes is not None:
            return [ip for ip in hosts if any(q.kind == "reply" for q in probes[ip])]
    with ThreadPoolExecutor(max_workers=32) as pool:
        up = list(pool.map(lambda ip: _opens(ip, port, two) if port is not None
                           else _parse_ping(_ping_text(ip, 1, two), 1).ok, hosts))
    return [ip for ip, ok in zip(hosts, up) if ok]


def scan(net: Net, allow_large: bool = False, port: int | None = None) -> list[IP]:
    """The addresses of a subnet that answer, in order. With port, a TCP check instead of ping."""
    if net.size > 1024 and not allow_large:
        raise ValueError(
            f"{net} is larger than a /22. A wide scan can trip security monitoring. "
            "If you mean it, write scan(net, allow_large=True)."
        )
    if port is not None and not 1 <= port <= 65535:
        raise ValueError(f"port {port} is out of range. A TCP port is 1 to 65535.")
    key = f"{net}" + (f" port {port}" if port is not None else "")
    with _Recorded(net, "scan" + (f" port {port}" if port is not None else "")):
        text = _saved("scan", key)
        if text is not None:
            try:
                return [IP(word) for word in text.split()]
            except ValueError:
                raise _damaged("scan", key) from None
        found = _answering(list(net.hosts), port)
        _save("scan", key, "".join(f"{ip}\n" for ip in found))
        return found


# ---------------------------------------------------------------- vendor

OUI_FILE = Path(__file__).parent / "data" / "oui.tsv"
_oui: dict[Path, dict[str, str]] = {}


def vendor(mac: MAC) -> str:
    """The maker of a MAC address, from the vendor list shipped with Bogolang. Empty text when unknown."""
    path = OUI_FILE
    if path not in _oui:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            raise RuntimeError(f"the vendor list is not installed (missing {path}). Reinstall Bogolang.") from None
        table: dict[str, str] = {}
        for line in lines:
            prefix, tab, name = line.partition("\t")
            if tab:
                table[re.sub(r"[:.-]", "", prefix.strip().lower())] = name.strip()
        _oui[path] = table
    return _oui[path].get(str(mac).replace(":", "")[:6], "")


# ---------------------------------------------------------------- now

class Moment:
    """A date and time that knows its zone."""

    __slots__ = ("_t",)

    def __init__(self, t: datetime) -> None:
        if t.tzinfo is None or t.utcoffset() is None:
            raise ValueError("a Moment needs a time with a zone. Use now() or give the datetime a tzinfo.")
        self._t = t

    def in_zone(self, zone: str) -> Moment:
        """The same moment as the clock of another zone shows it. zone as in now()."""
        return Moment(self._t.astimezone(clock.zone(zone)))

    @property
    def utc(self) -> Moment:
        """The same moment in UTC."""
        return self.in_zone("UTC")

    @property
    def hour(self) -> int:
        """The hour, 0 to 23, in the moment's own zone."""
        return self._t.hour

    @property
    def minute(self) -> int:
        """The minute, 0 to 59."""
        return self._t.minute

    @property
    def date(self) -> str:
        """The date as text, such as 2026-03-01, in the moment's own zone."""
        return self._t.strftime("%Y-%m-%d")

    @property
    def clock(self) -> str:
        """The time of day as text, such as 14:05, in the moment's own zone."""
        return self._t.strftime("%H:%M")

    def to_python(self) -> datetime:
        """The same moment as a Python datetime with its zone."""
        return self._t

    def __lt__(self, other: Moment) -> bool:
        return self._t < other._t

    def __le__(self, other: Moment) -> bool:
        return self._t <= other._t

    def __gt__(self, other: Moment) -> bool:
        return self._t > other._t

    def __ge__(self, other: Moment) -> bool:
        return self._t >= other._t

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Moment) and self._t == other._t

    def __hash__(self) -> int:
        return hash(self._t)

    def __add__(self, d: Duration) -> Moment:
        # In UTC, so a summer time change does not bend the sum.
        t = self._t.astimezone(timezone.utc) + timedelta(seconds=d.value)
        return Moment(t.astimezone(self._t.tzinfo))

    @overload
    def __sub__(self, other: Moment) -> Duration: ...
    @overload
    def __sub__(self, other: Duration) -> Moment: ...
    def __sub__(self, other: Moment | Duration) -> Duration | Moment:
        if isinstance(other, Moment):
            return Duration((self._t - other._t).total_seconds(), "s")
        return self + Duration(-other.value, "s")

    def __str__(self) -> str:
        name = self._t.tzname() or ""
        if not (name.isalpha() and len(name) <= 5):
            name = self._t.strftime("%z")
            name = f"{name[:3]}:{name[3:5]}"
        return f"{self._t:%Y-%m-%d %H:%M:%S} {name}"

    def __repr__(self) -> str:
        return f"Moment({self})"


def now(zone: str = "local") -> Moment:
    """The current time in a zone: "local", a short name such as "UTC", or a full name of the zone
    database such as "America/Lima". The short names (UTC, GMT, WAT, CET, CAT, SAST, EAT) are fixed
    offsets with no summer time: for a place with summer time, give its full name."""
    return Moment(clock.now_utc().astimezone(clock.zone(zone)))
