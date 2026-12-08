"""What Bogolang can do on each platform (DESIGN.md 26.6): one table, read by the other modules.

Each platform has its netmiko name and a list of things it has. A thing is either a command that
reads it ("routes": "show ip route") or "" for a thing that needs no command of its own (the change
block, the device timer, the configuration object, the acl() test). A thing that is not in the list
is one the platform does not have, or one Bogolang does not do on it yet.

A device of another maker is written netmiko:NAME. It gets sessions, show, run and saved outputs,
and nothing else.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bogolang.device import Device

__all__ = ["NETMIKO", "netmiko_name", "serial_type", "has", "command", "need", "from_word"]

_IOS = {"config": "show running-config", "routes": "show ip route", "interfaces": "show ip interface brief",
        "cdp": "show cdp neighbors detail", "lldp": "show lldp neighbors detail",
        "optics": "show interfaces transceiver detail", "change": "", "timer": "", "confobj": "", "acl": ""}

_TABLE: dict[str, tuple[str, dict[str, str]]] = {
    "ios": ("cisco_ios", _IOS),
    "iosxe": ("cisco_ios", _IOS),
    "asa": ("cisco_asa", {"config": "show running-config", "routes": "show route",
                          "interfaces": "show interface ip brief", "change": "", "confobj": ""}),
    # netmiko knows it as cisco_wlc_ssh, and it is the name the public templates use
    "aireos": ("cisco_wlc_ssh", {"config": "show run-config commands", "interfaces": "show interface summary",
                                 "cdp": "show cdp neighbors detail"}),
    "nxos": ("cisco_nxos", {"config": "show running-config", "routes": "show ip route",
                            "interfaces": "show ip interface brief", "cdp": "show cdp neighbors detail",
                            "lldp": "show lldp neighbors detail", "change": "", "confobj": ""}),
    # DESIGN.md 30. "paths" is the Junos form of the configuration object; "inherit" reads the
    # configuration with what it takes from groups.
    # The readers of 30.3 read the XML answers.
    "junos": ("juniper_junos", {"config": "show configuration", "confobj": "", "paths": "", "change": "", "timer": "", "acl": "",
                                "inherit": "show configuration | display inheritance no-comments",
                                "routes": "show route active-path | display xml",
                                "interfaces": "show interfaces terse | display xml",
                                "lldp": "show lldp neighbors detail | display xml",
                                "optics": "show interfaces diagnostics optics | display xml"}),
}
NETMIKO: dict[str, str] = {p: n for p, (n, _) in _TABLE.items()}
_OTHER = "netmiko:"


def _netmiko_types() -> list[str]:
    try:
        from netmiko.ssh_dispatcher import platforms
    except ImportError as e:  # netmiko imports pyserial itself
        from bogolang.device import _missing
        raise _missing("pyserial" if e.name == "serial" else "netmiko") from None
    return platforms


def netmiko_name(platform: str) -> str:
    """The name netmiko and the templates use. ValueError for a platform nobody knows."""
    if platform in NETMIKO:
        return NETMIKO[platform]
    if platform.startswith(_OTHER):
        name = platform[len(_OTHER):]
        if name not in _netmiko_types():
            raise ValueError(f"'{name}' is not a platform netmiko knows. Its names are written as in "
                             "netmiko's own list, for example netmiko:arista_eos or netmiko:hp_procurve.")
        return name
    raise ValueError(f"'{platform}' is not a known platform. Known platforms: {', '.join(NETMIKO)}, "
                     f"or {_OTHER}NAME for a device of another maker.")


# other common spellings of the platforms Bogolang knows, as inventory systems write them
_ALIASES = {"cisco_ios": "ios", "cisco_xe": "iosxe", "cisco_iosxe": "iosxe", "ios-xe": "iosxe", "ios_xe": "iosxe",
            "cisco_asa": "asa", "cisco_nxos": "nxos", "nx-os": "nxos", "nx_os": "nxos",
            "cisco_wlc": "aireos", "cisco_wlc_ssh": "aireos",
            "juniper_junos": "junos", "juniper": "junos"}


def from_word(word: str) -> str:
    """The Bogolang platform for a platform word of an inventory, or "" when the word is not known.
    Many inventory systems write the names of the SSH package (cisco_ios, arista_eos ...):
    those are understood, and a maker Bogolang has no table for becomes netmiko:NAME."""
    w = word.strip().lower()
    if w in NETMIKO or w.startswith("netmiko:"):
        return w
    if w in _ALIASES:
        return _ALIASES[w]
    return f"netmiko:{w}" if w and w in _netmiko_types() else ""


def serial_type(platform: str) -> str:
    """netmiko's driver for the console port of this platform."""
    name = netmiko_name(platform) + "_serial"
    types = _netmiko_types()
    if name not in types:
        ok = [p for p, n in NETMIKO.items() if f"{n}_serial" in types]
        raise ValueError(f"netmiko has no console driver for platform '{platform}'. "
                         f"serial() works on: {', '.join(ok)}.")
    return name


def has(platform: str, thing: str) -> bool:
    return platform in _TABLE and thing in _TABLE[platform][1]


def command(d: Device, thing: str) -> str | None:
    """The command that reads this thing on d's platform, None when the platform has none."""
    return _TABLE[d.platform][1].get(thing) if d.platform in _TABLE else None


def need(d: Device, thing: str, what: str) -> None:
    """Refuse, in one plain sentence, a platform that does not have this thing. `what` names the function."""
    netmiko_name(d.platform)  # an unknown platform says so first
    if has(d.platform, thing):
        return
    ok = [p for p in _TABLE if has(p, thing)]
    other = " A netmiko: platform gets sessions, show, run and saved outputs only." if d.platform.startswith(_OTHER) else ""
    raise ValueError(f"{what} does not work on platform '{d.platform}' ({d.name}). "
                     f"Supported platforms: {', '.join(ok)}.{other}")
