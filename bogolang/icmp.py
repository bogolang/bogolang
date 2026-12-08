"""The one place that sends ping and trace probes (DESIGN.md 53.8, 58).

No system tool is started and no text is read. Nothing here needs an administrator right:

    Linux    ping   the ICMP socket for ordinary users (a setting of the system may refuse it:
                    available() says so, and reach.py then uses the ping command of the system)
             trace  the same socket with a rising hop limit; where the setting refuses it, UDP
                    probes, whose answers come on the error queue
    Windows  both   the ICMP interface of Windows itself (iphlpapi), the one ping.exe uses
             a ping with a DSCP mark: a raw ICMP socket, because the interface drops the mark
             (tried on 2026-11-20, DESIGN.md 59.12)

Addresses are text here, IPv4 or IPv6. What came back for one packet is a Probe.
"""
from __future__ import annotations

import errno
import os
import select
import socket
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

WINDOWS = sys.platform == "win32"


@dataclass(frozen=True, slots=True)
class Probe:
    """What came back for one packet.

    kind: "reply" (the target answered), "timeout", "ttl" (a router on the way said the hop limit
    ended), "unreachable", "too_big" (the packet may not be split and does not fit; limit is the
    size the path takes, 0 when nobody said), "error" (the system refused to send; detail says why)."""

    kind: str
    who: str = ""
    ms: float = -1.0
    limit: int = 0
    detail: str = ""


def _v6(address: str) -> bool:
    return ":" in address


# ============================================================================ Linux

# numbers of <linux/in.h>, <linux/in6.h> and <linux/errqueue.h>, which Python does not all name
_IP_RECVERR, _IP_MTU_DISCOVER, _PMTU_DONT, _PMTU_DO = 11, 10, 0, 2
_IPV6_RECVERR, _IPV6_MTU_DISCOVER, _IPV6_TCLASS, _IPV6_DONTFRAG = 25, 23, 67, 62
_MSG_ERRQUEUE = 0x2000
_ORIGIN_LOCAL, _ORIGIN_ICMP, _ORIGIN_ICMP6 = 1, 2, 3


def _options(s: socket.socket, v6: bool, ttl: int, dont_fragment: bool, dscp: int) -> None:
    if v6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_UNICAST_HOPS, ttl)
        s.setsockopt(socket.IPPROTO_IPV6, _IPV6_TCLASS, dscp << 2)
        s.setsockopt(socket.IPPROTO_IPV6, _IPV6_MTU_DISCOVER, _PMTU_DO if dont_fragment else _PMTU_DONT)
        s.setsockopt(socket.IPPROTO_IPV6, _IPV6_DONTFRAG, 1 if dont_fragment else 0)
        s.setsockopt(socket.IPPROTO_IPV6, _IPV6_RECVERR, 1)
    else:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, dscp << 2)
        s.setsockopt(socket.IPPROTO_IP, _IP_MTU_DISCOVER, _PMTU_DO if dont_fragment else _PMTU_DONT)
        s.setsockopt(socket.IPPROTO_IP, _IP_RECVERR, 1)


def _from_error(v6: bool, anc: list[tuple[int, int, bytes]], ms: float) -> Probe | None:
    """One entry of the error queue as a Probe. None when it is not an entry we know."""
    level, kind = (socket.IPPROTO_IPV6, _IPV6_RECVERR) if v6 else (socket.IPPROTO_IP, _IP_RECVERR)
    for lvl, typ, data in anc:
        if lvl != level or typ != kind or len(data) < 16:
            continue
        number, origin, icmp_type, code, _pad, info, _data = struct.unpack_from("=IBBBBII", data)
        who = ""
        if v6 and len(data) >= 16 + 24:
            who = socket.inet_ntop(socket.AF_INET6, data[24:40])
        elif not v6 and len(data) >= 16 + 8:
            who = socket.inet_ntop(socket.AF_INET, data[20:24])
        if origin == _ORIGIN_LOCAL:
            if number == errno.EMSGSIZE:
                return Probe("too_big", limit=info)
            return Probe("error", detail=errno.errorcode.get(number, str(number)))
        if origin == _ORIGIN_ICMP:
            if icmp_type == 11:
                return Probe("ttl", who, ms)
            if icmp_type == 3 and code == 4:
                return Probe("too_big", who, ms, limit=info)
            if icmp_type == 3 and code == 3:
                return Probe("reply", who, ms, detail="port closed")  # the target itself: the end of a trace
            return Probe("unreachable", who, ms, detail=f"ICMP type {icmp_type} code {code}")
        if origin == _ORIGIN_ICMP6:
            if icmp_type == 3:
                return Probe("ttl", who, ms)
            if icmp_type == 2:
                return Probe("too_big", who, ms, limit=info)
            if icmp_type == 1 and code == 4:
                return Probe("reply", who, ms, detail="port closed")
            return Probe("unreachable", who, ms, detail=f"ICMPv6 type {icmp_type} code {code}")
    return None


def _linux_available() -> bool:
    try:
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP).close()
    except OSError:
        return False
    return True


def _linux_echo_many(targets: list[str], count: int, interval: float, timeout: float, size: int, ttl: int,
                     dont_fragment: bool, dscp: int, source: str | None) -> dict[str, list[Probe]]:
    """Every target gets `count` packets, `interval` apart, all targets at the same time, on one
    socket for IPv4 and one for IPv6. An answer is matched by its sender and its sequence number."""
    if sys.platform == "win32":  # written so that the type check on Windows skips what follows
        raise RuntimeError("this is the Linux way")
    result: dict[str, list[Probe]] = {t: [Probe("timeout")] * count for t in targets}
    socks: dict[bool, socket.socket] = {}
    try:
        for v6 in sorted({_v6(t) for t in targets}):
            s = socket.socket(socket.AF_INET6 if v6 else socket.AF_INET, socket.SOCK_DGRAM,
                              socket.IPPROTO_ICMPV6 if v6 else socket.IPPROTO_ICMP)
            s.setblocking(False)
            _options(s, v6, ttl, dont_fragment, dscp)
            if source is not None and _v6(source) == v6:
                s.bind((source, 0))
            socks[v6] = s
        payload = bytes(i & 0xFF for i in range(size))
        start = time.perf_counter()
        waiting: dict[tuple[str, int], float] = {}  # (target, sequence) -> when it left; removed when answered

        def drain() -> None:
            """Take what has come back, without waiting."""
            for v6, s in socks.items():
                while True:  # the errors first: a packet too big, a router that says no
                    try:
                        data, anc, _flags, addr = s.recvmsg(256, 512, _MSG_ERRQUEUE)
                    except OSError:
                        break
                    if len(data) >= 8:
                        key = (str(addr[0]).split("%")[0], struct.unpack_from("!H", data, 6)[0])
                        if key in waiting:
                            found = _from_error(v6, anc, (time.perf_counter() - waiting[key]) * 1000)
                            if found is not None:
                                result[key[0]][key[1]] = found
                                del waiting[key]
                while True:
                    try:
                        data, addr = s.recvfrom(65535)
                    except OSError:
                        break
                    got = time.perf_counter()
                    if len(data) >= 8 and data[0] == (129 if v6 else 0):
                        key = (str(addr[0]).split("%")[0], struct.unpack_from("!H", data, 6)[0])
                        if key in waiting:
                            result[key[0]][key[1]] = Probe("reply", key[0], (got - waiting.pop(key)) * 1000)

        next_seq = 0
        while next_seq < count or waiting:
            now = time.perf_counter()
            if next_seq < count and now >= start + next_seq * interval:
                for n, t in enumerate(targets):
                    v6 = _v6(t)
                    packet = struct.pack("!BBHHH", 128 if v6 else 8, 0, 0, 0, next_seq & 0xFFFF) + payload
                    key = (t, next_seq)
                    try:
                        socks[v6].sendto(packet, (t, 0))
                    except OSError as e:
                        if e.errno == errno.EMSGSIZE:
                            result[t][next_seq] = Probe("too_big")
                            try:  # the system also says which size it would take
                                _d, anc, _f, _a = socks[v6].recvmsg(256, 512, _MSG_ERRQUEUE)
                                result[t][next_seq] = _from_error(v6, anc, -1.0) or Probe("too_big")
                            except OSError:
                                pass
                        else:
                            result[t][next_seq] = Probe("error", detail=e.strerror or str(e))
                        continue
                    waiting[key] = time.perf_counter()
                    if n % 16 == 15:
                        # read while sending: the answers of hundreds of hosts come at once, and what the
                        # socket cannot hold is thrown away by the system (seen: 32 of 254 lost)
                        drain()
                next_seq += 1
                continue
            for key in [k for k, t0 in waiting.items() if now - t0 >= timeout]:
                del waiting[key]
            if not waiting and next_seq >= count:
                break
            pause = 0.02 if waiting else max(0.0, start + next_seq * interval - now)
            if next_seq < count:
                pause = min(pause, max(0.0, start + next_seq * interval - now))
            select.select(list(socks.values()), [], [], pause)
            drain()
    finally:
        for s in socks.values():
            s.close()
    return result


def _linux_trace_probes(target: str, ttl: int, probes: int, timeout: float, dscp: int,
                        s: socket.socket) -> list[Probe]:
    """`probes` UDP packets with this hop limit, one after the other, all with the same ports so that
    routers that share the load keep them on one path.
    ponytail: an answer that comes after its own timeout is taken for the next probe's. Rare with a
    timeout of seconds; a mark in each packet would end it, but routers send too little of it back."""
    if sys.platform == "win32":  # written so that the type check on Windows skips what follows
        raise RuntimeError("this is the Linux way")
    v6 = _v6(target)
    found: list[Probe] = []
    if v6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_UNICAST_HOPS, ttl)
    else:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
    for _ in range(probes):
        while True:  # what is left of the probe before
            try:
                s.recvmsg(256, 512, _MSG_ERRQUEUE)
            except OSError:
                break
        t0 = time.perf_counter()
        try:
            s.sendto(b"bogolang trace probe....", (target, 33434))
        except OSError as e:
            found.append(Probe("error", detail=e.strerror or str(e)))
            continue
        answer = Probe("timeout")
        while time.perf_counter() - t0 < timeout:
            select.select([s], [], [], 0.005)
            try:
                _data, anc, _flags, _addr = s.recvmsg(256, 512, _MSG_ERRQUEUE)
            except OSError:
                continue
            got = _from_error(v6, anc, (time.perf_counter() - t0) * 1000)
            if got is not None:
                answer = got
                break
        found.append(answer)
    return found


def _linux_trace_socket(target: str, dscp: int) -> socket.socket:
    v6 = _v6(target)
    s = socket.socket(socket.AF_INET6 if v6 else socket.AF_INET, socket.SOCK_DGRAM)
    s.setblocking(False)
    _options(s, v6, 1, False, dscp)
    return s


# ============================================================================ Windows

_STATUS = {11010: "timeout", 11013: "ttl", 11014: "ttl", 11009: "too_big",
           11002: "unreachable", 11003: "unreachable", 11004: "unreachable", 11005: "unreachable"}


def _windows_echo(target: str, timeout: float, size: int, ttl: int, dont_fragment: bool, source: str | None) -> Probe:
    """One echo through the ICMP interface of Windows. The time is measured here: Windows gives whole
    milliseconds only."""
    if sys.platform != "win32":  # written so that the type check on Linux skips what follows
        raise RuntimeError("this is the Windows way")
    import ctypes
    from ctypes import wintypes

    class Options(ctypes.Structure):  # IP_OPTION_INFORMATION
        _fields_ = [("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte), ("Flags", ctypes.c_ubyte),
                    ("OptionsSize", ctypes.c_ubyte), ("OptionsData", ctypes.c_void_p)]

    class Reply4(ctypes.Structure):  # ICMP_ECHO_REPLY
        _fields_ = [("Address", wintypes.DWORD), ("Status", wintypes.ULONG), ("RoundTripTime", wintypes.ULONG),
                    ("DataSize", wintypes.USHORT), ("Reserved", wintypes.USHORT), ("Data", ctypes.c_void_p),
                    ("Options", Options)]

    class Address6(ctypes.Structure):  # IPV6_ADDRESS_EX
        _pack_ = 1
        _fields_ = [("port", wintypes.USHORT), ("flowinfo", wintypes.ULONG), ("addr", ctypes.c_ubyte * 16),
                    ("scope", wintypes.ULONG)]

    class Reply6(ctypes.Structure):  # ICMPV6_ECHO_REPLY
        _fields_ = [("Address", Address6), ("Status", wintypes.ULONG), ("RoundTripTime", ctypes.c_uint)]

    class Sock6(ctypes.Structure):  # SOCKADDR_IN6
        _fields_ = [("family", ctypes.c_short), ("port", wintypes.USHORT), ("flowinfo", wintypes.ULONG),
                    ("addr", ctypes.c_ubyte * 16), ("scope", wintypes.ULONG)]

    ip = ctypes.WinDLL("iphlpapi", use_last_error=True)
    v6 = _v6(target)
    data = bytes(i & 0xFF for i in range(size))
    opt = Options(ttl, 0, 2 if dont_fragment else 0, 0, None)
    wait = max(1, round(timeout * 1000))
    make = ip.Icmp6CreateFile if v6 else ip.IcmpCreateFile
    make.restype = wintypes.HANDLE
    handle = make()
    try:
        if v6:
            def sock(address: str) -> Sock6:
                return Sock6(socket.AF_INET6, 0, 0, (ctypes.c_ubyte * 16)(*socket.inet_pton(socket.AF_INET6, address)), 0)

            buf = ctypes.create_string_buffer(ctypes.sizeof(Reply6) + size + 8 + 64)
            ip.Icmp6SendEcho2.restype = wintypes.DWORD
            ip.Icmp6SendEcho2.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.POINTER(Sock6), ctypes.POINTER(Sock6), ctypes.c_char_p, wintypes.WORD,
                                          ctypes.POINTER(Options), ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
            src, dst = sock(source or "::"), sock(target)
            t0 = time.perf_counter()
            n = ip.Icmp6SendEcho2(handle, None, None, None, ctypes.byref(src), ctypes.byref(dst), data, size,
                                  ctypes.byref(opt), buf, len(buf), wait)
            ms = (time.perf_counter() - t0) * 1000
            if n == 0:
                status, who = ctypes.get_last_error(), ""
            else:
                r6 = Reply6.from_buffer(buf)
                status, who = int(r6.Status), socket.inet_ntop(socket.AF_INET6, bytes(r6.Address.addr))
        else:
            def number(address: str) -> int:
                return int(struct.unpack("<I", socket.inet_aton(address))[0])

            buf = ctypes.create_string_buffer(ctypes.sizeof(Reply4) + size + 8 + 64)
            t0 = time.perf_counter()
            if source is None:
                ip.IcmpSendEcho.restype = wintypes.DWORD
                ip.IcmpSendEcho.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p, wintypes.WORD,
                                            ctypes.POINTER(Options), ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
                n = ip.IcmpSendEcho(handle, number(target), data, size, ctypes.byref(opt), buf, len(buf), wait)
            else:
                ip.IcmpSendEcho2Ex.restype = wintypes.DWORD
                ip.IcmpSendEcho2Ex.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                               wintypes.DWORD, wintypes.DWORD, ctypes.c_char_p, wintypes.WORD,
                                               ctypes.POINTER(Options), ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
                n = ip.IcmpSendEcho2Ex(handle, None, None, None, number(source), number(target), data, size,
                                       ctypes.byref(opt), buf, len(buf), wait)
            ms = (time.perf_counter() - t0) * 1000
            if n == 0:
                status, who = ctypes.get_last_error(), ""
            else:
                r4 = Reply4.from_buffer(buf)
                status, who = int(r4.Status), socket.inet_ntoa(struct.pack("<I", r4.Address))
    finally:
        ip.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
        ip.IcmpCloseHandle(handle)
    if status == 0:
        return Probe("reply", who, ms)
    kind = _STATUS.get(status)
    if kind is None:
        return Probe("error", who, detail=f"Windows answered with the code {status}")
    return Probe(kind, who, ms if kind != "timeout" else -1.0)


def _windows_echo_many(targets: list[str], count: int, interval: float, timeout: float, size: int, ttl: int,
                       dont_fragment: bool, source: str | None) -> dict[str, list[Probe]]:
    def one(target: str) -> list[Probe]:
        found: list[Probe] = []
        for i in range(count):
            t0 = time.perf_counter()
            found.append(_windows_echo(target, timeout, size, ttl, dont_fragment, source))
            rest = interval - (time.perf_counter() - t0)
            if i + 1 < count and rest > 0:
                time.sleep(rest)
        return found

    # ponytail: one thread per target that waits in Windows, 256 at a time. The form of the interface
    # that does not wait would serve thousands at once; add it when a scan of that size is slow.
    with ThreadPoolExecutor(max_workers=min(256, max(1, len(targets)))) as pool:
        return dict(zip(targets, pool.map(one, targets)))


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    total = sum(int(word) for word in struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    return ~(total + (total >> 16)) & 0xFFFF


def _windows_can_mark() -> bool:
    try:
        socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP).close()
    except OSError:
        return False
    return True


def _windows_marked_echo_many(targets: list[str], count: int, interval: float, timeout: float, size: int, ttl: int,
                              dont_fragment: bool, dscp: int, source: str | None) -> dict[str, list[Probe]]:
    """Echo packets with a DSCP mark, IPv4 only: the ICMP interface of Windows drops the mark, a raw
    socket with IP_TOS keeps it. One socket for all the targets; an answer is matched by its sender,
    our number and its sequence number. What comes back holds its IP header."""
    result: dict[str, list[Probe]] = {t: [Probe("timeout")] * count for t in targets}
    ident = os.getpid() & 0xFFFF
    s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
    try:
        s.setblocking(False)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, dscp << 2)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
        s.setsockopt(socket.IPPROTO_IP, 14, 1 if dont_fragment else 0)  # IP_DONTFRAGMENT of Windows
        s.bind((source or "0.0.0.0", 0))
        payload = bytes(i & 0xFF for i in range(size))
        waiting: dict[tuple[str, int], float] = {}
        start = time.perf_counter()

        def drain() -> None:
            while True:
                try:
                    data, addr = s.recvfrom(65535)
                except OSError:
                    return
                got = time.perf_counter()
                at = (data[0] & 15) * 4
                if len(data) < at + 8:
                    continue
                kind = data[at]
                if kind == 0 and struct.unpack_from("!H", data, at + 4)[0] == ident:
                    key = (str(addr[0]), struct.unpack_from("!H", data, at + 6)[0])
                    if key in waiting:
                        result[key[0]][key[1]] = Probe("reply", key[0], (got - waiting.pop(key)) * 1000)
                elif kind in (3, 11) and len(data) >= at + 8 + 28:
                    inner = at + 8  # the start of our own packet, as the router sends it back
                    ours = inner + (data[inner] & 15) * 4
                    if len(data) < ours + 8 or struct.unpack_from("!H", data, ours + 4)[0] != ident:
                        continue
                    key = (socket.inet_ntoa(data[inner + 16:inner + 20]), struct.unpack_from("!H", data, ours + 6)[0])
                    if key in waiting:
                        ms = (got - waiting.pop(key)) * 1000
                        if kind == 11:
                            result[key[0]][key[1]] = Probe("ttl", str(addr[0]), ms)
                        elif data[at + 1] == 4:
                            result[key[0]][key[1]] = Probe("too_big", str(addr[0]), ms,
                                                           limit=struct.unpack_from("!H", data, at + 6)[0])
                        else:
                            result[key[0]][key[1]] = Probe("unreachable", str(addr[0]), ms,
                                                           detail=f"ICMP type 3 code {data[at + 1]}")

        next_seq = 0
        while next_seq < count or waiting:
            now = time.perf_counter()
            if next_seq < count and now >= start + next_seq * interval:
                for n, t in enumerate(targets):
                    body = struct.pack("!BBHHH", 8, 0, 0, ident, next_seq & 0xFFFF) + payload
                    packet = body[:2] + struct.pack("!H", _checksum(body)) + body[4:]
                    try:
                        s.sendto(packet, (t, 0))
                    except OSError as e:
                        too_big = getattr(e, "winerror", 0) == 10040
                        result[t][next_seq] = Probe("too_big") if too_big else Probe("error", detail=e.strerror or str(e))
                        continue
                    waiting[(t, next_seq)] = time.perf_counter()
                    if n % 16 == 15:
                        drain()
                next_seq += 1
                continue
            for key in [k for k, t0 in waiting.items() if now - t0 >= timeout]:
                del waiting[key]
            if not waiting and next_seq >= count:
                break
            pause = 0.02 if waiting else max(0.0, start + next_seq * interval - now)
            if next_seq < count:
                pause = min(pause, max(0.0, start + next_seq * interval - now))
            select.select([s], [], [], pause)
            drain()
    finally:
        s.close()
    return result


# ============================================================================ what reach.py calls

def available() -> bool:
    """False on a Linux whose setting refuses the ICMP socket to this user (DESIGN.md 53.8)."""
    return True if WINDOWS else _linux_available()


def dscp_refused(what: str, v6: bool) -> str:
    """Empty where a DSCP mark can be set on these packets. Otherwise the sentence that says why not.
    what is "ping" or "trace". On Linux a mark is always possible. On Windows (DESIGN.md 59.12) a ping
    over IPv4 is marked through a raw socket, where the PC allows one to this user."""
    if not WINDOWS:
        return ""
    if what == "trace":
        return ("On Windows, trace cannot put a DSCP mark on its probes: the ICMP interface of Windows "
                "drops the mark. Leave dscp out here, or run this on Linux.")
    if v6:
        return "On Windows, a DSCP mark is set on IPv4 pings only. Leave dscp out for an IPv6 address."
    if not _windows_can_mark():
        return ("A ping with a DSCP mark needs a raw socket, and Windows refuses one to this user on this PC. "
                "Run this as an administrator, or leave dscp out.")
    return ""


def echo_many(targets: list[str], count: int, interval: float, timeout: float, size: int, ttl: int,
              dont_fragment: bool, dscp: int, source: str | None) -> dict[str, list[Probe]]:
    """`count` echo packets to every target, all targets at the same time. Times in seconds."""
    if not targets:
        return {}
    if WINDOWS:
        if dscp:
            return _windows_marked_echo_many(targets, count, interval, timeout, size, ttl, dont_fragment, dscp, source)
        return _windows_echo_many(targets, count, interval, timeout, size, ttl, dont_fragment, source)
    return _linux_echo_many(targets, count, interval, timeout, size, ttl, dont_fragment, dscp, source)


def trace_hops(target: str, max_hops: int, probes: int, timeout: float, dscp: int) -> list[list[Probe]]:
    """The probes of each hop, from hop 1, up to the hop where the target answered or said no."""
    hops: list[list[Probe]] = []
    # Linux: echo probes, as on Windows, where the ICMP socket is allowed. A first real trace showed why
    # (DESIGN.md 59.12): many targets and firewalls answer an echo and stay silent to a UDP probe, so a
    # UDP trace never saw its end. UDP probes stay for the Linux that refuses the ICMP socket.
    echo = not WINDOWS and _linux_available()
    s = None if WINDOWS or echo else _linux_trace_socket(target, dscp)
    try:
        for ttl in range(1, max_hops + 1):
            if WINDOWS:
                got = [_windows_echo(target, timeout, 32, ttl, False, None) for _ in range(probes)]
            elif s is None:
                got = _linux_echo_many([target], probes, 0.05, timeout, 32, ttl, False, dscp, None)[target]
            else:
                got = _linux_trace_probes(target, ttl, probes, timeout, dscp, s)
            hops.append(got)
            if any(p.kind in ("reply", "unreachable", "error") for p in got):
                break
    finally:
        if s is not None:
            s.close()
    return hops
