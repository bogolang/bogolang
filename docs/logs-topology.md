# Logs and topology

This page covers two groups of commands. The first reads log events from a device or from a
saved file. The second reads the CDP and LLDP neighbours of devices and draws the topology they
make.

Both only read. A device is reached through a read-only session, as on the
[devices page](devices.md). With `bogo run --replay FOLDER` the saved outputs are read and
nothing connects (see [the tools](tools.md)).

## Log events

| Command | Gives |
|---|---|
| `logs(d: Device, zone: str = 'local')` | `list[LogEvent]`, read from the device |
| `read_logs(path: str, zone: str = 'local')` | `list[LogEvent]`, read from a saved file |

`logs(d)` sends one command. On a Cisco device it is `show logging`. On a Junos device it is
`show log messages | no-more`. A Junos device that refuses the command, for example because the
user has no right to read the file, stops the program with a sentence that names the device and
the command.

`read_logs(path)` reads a file saved from a device or from a syslog server. Nothing in the file
raises an error: a line that cannot be read is skipped.

### What a line must hold

- **A Cisco line** is an event only when it holds a message code such as `%LINK-3-UPDOWN:`.
  ASA codes are read the same way.
- **A line in the usual syslog form** (`Nov 18 07:36:33 host program[123]: text`) is an event
  with no severity. A Junos file and a Linux file cannot be told apart, so both are read this
  way. When a Junos line carries its priority (`%DAEMON-5-RPD_RT_HWM_NOTICE:`), the severity is
  read from it.
- A line `last message repeated N times` is skipped.

### The `LogEvent`

| Field | Type | What it holds |
|---|---|---|
| `.time` | `Moment \| None` | The time the device wrote; `None` when the line has none (an uptime stamp) |
| `.device` | `str` | The device name: the one of `logs(d)`, or the host written on the line of a server file |
| `.facility` | `str` | On Cisco the part before the severity (`LINK`); on Junos and Linux the program (`rpd`, `sshd`) |
| `.severity` | `int \| None` | 0 (emergency) to 7 (debug); `None` when the line does not say |
| `.mnemonic` | `str` | The last part of the code (`UPDOWN`) |
| `.code` | `str` | The code as written, without the `%`: `LINK-3-UPDOWN`, `AUTH-6`, `UI_COMMIT` |
| `.message` | `str` | The text after the code |
| `.raw` | `str` | The whole line |

### Time and zone

A device often writes no year and no zone.

- The zone is the one given with `zone=`. It takes `"local"` (the zone of the computer), `"UTC"`
  or a full name such as `"America/Bogota"`. The short names `GMT`, `WAT`, `CET`, `CAT`, `SAST`
  and `EAT` are taken too, as fixed offsets with no summer time; for a place with summer time
  give its full name. A wrong name stops the program before anything is
  contacted.
- A zone written on the line is used when Bogolang knows it. Otherwise the zone given is used.
- A stamp with no year takes the current year, or the year before when the current one would
  put the event more than a day in the future.
- In a file from a syslog server, the device's own time is used when the line has one, else the
  server's.

A device may write its log times in UTC while its clock shows local time. Bogolang cannot see
this from the lines, because they carry no zone. Then `logs(d, zone="UTC")` is the right call.
On IOS the line `service timestamps log datetime localtime show-timezone` on the device removes
the doubt.

### An example

A file saved from a syslog server:

```
Nov 18 07:30:02 192.0.2.1 120: Nov 18 07:30:01.512: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/24, changed state to down
Nov 18 07:30:03 192.0.2.1 121: Nov 18 07:30:02.514: %LINEPROTO-5-UPDOWN: Line protocol on Interface GigabitEthernet1/0/24, changed state to down
Nov 18 07:31:10 192.0.2.2 88: Nov 18 07:31:09: %SYS-5-CONFIG_I: Configured from console by admin on vty0 (198.51.100.7)
Nov 18 07:36:33 edge-fw1 sshd[812]: Accepted publickey for admin from 198.51.100.7 port 51515
this line is not a log event
```

```bogo
events: list[LogEvent] = read_logs("syslog.log", zone="UTC")
for e in events:
    print(e.time, e.device, e.code, e.severity, e.message)
table(events, ["time", "device", "code", "message"])
```

The output:

```
2026-11-18 07:30:01 UTC 192.0.2.1 LINK-3-UPDOWN 3 Interface GigabitEthernet1/0/24, changed state to down
2026-11-18 07:30:02 UTC 192.0.2.1 LINEPROTO-5-UPDOWN 5 Line protocol on Interface GigabitEthernet1/0/24, changed state to down
2026-11-18 07:31:09 UTC 192.0.2.2 SYS-5-CONFIG_I 5 Configured from console by admin on vty0 (198.51.100.7)
2026-11-18 07:36:33 UTC edge-fw1  None Accepted publickey for admin from 198.51.100.7 port 51515
time                     device     code                message
-----------------------  ---------  ------------------  -----------------------------------------------------------------------
2026-11-18 07:30:01 UTC  192.0.2.1  LINK-3-UPDOWN       Interface GigabitEthernet1/0/24, changed state to down
2026-11-18 07:30:02 UTC  192.0.2.1  LINEPROTO-5-UPDOWN  Line protocol on Interface GigabitEthernet1/0/24, changed state to down
2026-11-18 07:31:09 UTC  192.0.2.2  SYS-5-CONFIG_I      Configured from console by admin on vty0 (198.51.100.7)
2026-11-18 07:36:33 UTC  edge-fw1                       Accepted publickey for admin from 198.51.100.7 port 51515
```

The fourth line has no Cisco code. It is an event with no severity, and its facility is
`sshd`. The fifth line is skipped.

### Filtering and counting

Filtering is plain Bogolang. Because `.severity` may be `None`, the check refuses
`e.severity <= 3` until the program says what an unknown severity means:

```bogo
events: list[LogEvent] = read_logs("syslog.log")
serious: list[LogEvent] = [e for e in events if e.severity is not None and e.severity <= 3]
flaps: list[LogEvent] = [e for e in events if e.mnemonic == "UPDOWN"]
print(len(serious), "serious,", len(flaps), "up or down")
```

Inside an `on syslog` block the severity is always a number: a syslog packet always carries
one. That block gets a `SyslogEvent`, described on the
[watching and listening page](watch-listen.md).

### `SyslogEvent`

A `SyslogEvent` is a `LogEvent` with two more fields, both always known:

| Field | Type | What it holds |
|---|---|---|
| `.source` | `IP` | The address the packet came from |
| `.received` | `Moment` | When it arrived, by the clock of this computer |

An event read from a file or from `show logging` is a plain `LogEvent`. So a table of such
events keeps its eight columns.

## Neighbours

| Command | Gives |
|---|---|
| `neighbors(d: Device)` | `list[Neighbor]`, one entry per neighbour and local port, sorted by local port |

It opens one session and sends the CDP and LLDP commands the platform has:

| Platform | Commands |
|---|---|
| `ios`, `iosxe`, `nxos` | `show cdp neighbors detail`, `show lldp neighbors detail` |
| `aireos` | `show cdp neighbors detail` |
| `junos` | `show lldp neighbors detail \| display xml` |
| `asa` | none: `neighbors` refuses the device with a sentence that names the platforms that work, those with CDP or LLDP |

A neighbour seen by both protocols is listed once. Its source is then `"cdp+lldp"`: the CDP
values come first and LLDP fills the gaps. A protocol that is off on the device gives no
neighbours. It is not an error. An answer that cannot be read as a table also gives no
neighbours and is not an error, but one line on the error output says so:
`neighbors(): the LLDP answer of NAME could not be read. It gives no neighbours.` (or `CDP`).
An answer counts as not read when the reader fails on it, or when it names no neighbour though
the answer holds entries (`Device ID` for CDP, `Chassis id` for LLDP) or a line of refusal from
the device, which opens with `%`. Rows that the reader gives without a neighbour's name count
as none. An empty answer is a device with no neighbour.

An answer that the reader reads only in part gives no neighbours from that protocol either, with
one line that says why, for example:
`neighbors(): the CDP answer of NAME could not be read whole: NAME answered 'show cdp neighbors
detail' with 3 neighbour entries, and the known layout read 2 of them. It gives no neighbours.`
The entries are counted by their first line: `Device ID:` for CDP, `Local Intf:` for LLDP on IOS
and IOS-XE, `Chassis id:` for LLDP on NX-OS. An address line under a neighbour of a form Bogolang
does not read gives such a line too. On IOS and IOS-XE an LLDP address line `Other:` followed by
text, a management address that is not an IP address, is passed over: the neighbour is kept, with
the IP address of its block if it has one. On IOS and IOS-XE a line `Age: N seconds` of an LLDP
answer (seen on IOS-XE 26.02.1; written with digits, spaces and tabs only) is passed over too; before 0.4.0 the layout refused the whole answer
there. An answer the layout itself cannot read keeps the
message of earlier versions, which names no line. An LLDP entry on NX-OS whose system name is missing, is `not
advertised` or is more than one word gives no neighbour, as before, and is not an error.
On Junos it is different: an XML answer that cannot be read is an error, and so is a neighbour
entry with neither a system name nor a chassis id.

| Field | Type | What it holds |
|---|---|---|
| `.device` | `str` | The local device |
| `.local_port` | `Intf` | The local port |
| `.name` | `str` | The neighbour's name, as it announces it |
| `.port` | `str` | The neighbour's port, as it announces it |
| `.platform` | `str` | The neighbour's platform, when announced |
| `.ip` | `IP \| None` | Its management address, when announced |
| `.source` | `str` | `"cdp"`, `"lldp"` or `"cdp+lldp"` |
| `.addresses` | `tuple[IP, ...]` | Every management address it announces, IPv4 and IPv6, link-local ones included, in the order of the answer, each once |

`.ip` is the IPv4 address the answer gives for the neighbour. For CDP it is the first IPv4
address of the neighbour's `Entry address(es)` (on NX-OS, of its `Mgmt address(es)`), also when
an IPv6 address is listed before it. For LLDP on IOS and IOS-XE it is the last `IP:` line of the
entry, as the layout reads it; on Junos the first IPv4 management address, but when the first
management address of a Junos entry cannot be read, `.ip` is `None`, as before. When `.addresses` holds
no IPv4 address at all, `.ip` is the first IPv6 address of `.addresses` that is not link-local, multicast,
loopback or unspecified (a unique local address of `fc00::/7` counts), else `None`. So `.ip` is never
a link-local address. On CDP an IPv4 address of another block (`Management address(es)`, or
`Interface address(es)` on NX-OS) is in `.addresses` only, never `.ip`, and as it is an IPv4
address, an IPv6 address does not fill `.ip` either: `.ip` is then `None`. On NX-OS LLDP only the
IPv4 address is read: an IPv6 one is not. A zone after an IPv6 address (`%Vlan1`) is cut off.
When CDP and LLDP see the same neighbour on one port, `.addresses` holds CDP's addresses, then
LLDP's that are not already there. `topology` reads the neighbours the same way. On one port the
two are the same neighbour when their names are, by the rules of [`topology`](#topology).

```bogo
sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
for n in neighbors(sw1):
    print(n.local_port, n.name, n.port, n.platform, n.ip, n.source)
```

Run with `--replay` on saved outputs, it printed:

```
Gi1/0/1 access-sw2.example.net GigabitEthernet1/0/49 cisco C9300-48P 192.0.2.2 cdp
Gi1/0/48 edge-rt1 GigabitEthernet0/0/0 cisco ISR4331/K9 192.0.2.254 cdp+lldp
```

A neighbour that announces both families gives both in `.addresses`, and its IPv4 address in
`.ip`. The router may be reached at an IPv6 address itself:

```bogo
rt1: Device = Device(name="edge-rt1", ip=ip"2001:db8:0:a::1", platform="iosxe")
for n in neighbors(rt1):
    print(n.local_port, n.name, n.ip, n.addresses, n.source)
```

Run with `--replay` on the answers of a virtual IOS-XE router in a lab, it printed:

```
Eth0/1 R2.lab.example 192.0.2.2 (IP("192.0.2.2"), IP("2001:db8:0:a::2"), IP("fe80::a8bb:ccff:fe00:210")) cdp+lldp
Eth0/2 R2.lab.example 192.0.2.6 (IP("192.0.2.6"), IP("2001:db8:0:b::2"), IP("fe80::2")) cdp+lldp
Eth0/3 R2.lab.example 198.51.100.2 (IP("198.51.100.2"), IP("2001:db8:0:100::2"), IP("fe80::a8bb:ccff:fe00:230")) cdp+lldp
```

An LLDP neighbour that announces no system name is skipped. A local port whose name Bogolang
cannot read is skipped too.

## Topology

| Command | Gives |
|---|---|
| `topology(devices: list[Device], parallel: int = 10)` | `Topology` |

`topology` reads the neighbours of every device, `parallel` at a time. A device that fails does
not stop the others: it goes to `.failed` with the reason. A device from which no neighbour
answer could be read, while none said its protocol was off, goes there too, with the reason
`the neighbour answers could not be read`. A device with one answer that could be read keeps
its links.

| Member | What it gives |
|---|---|
| `.nodes` | `list[str]`: every name seen, inventory devices and neighbours outside it |
| `.links` | `list[Link]`: each with `.a`, `.a_port`, `.b`, `.b_port` |
| `.failed` | `list[tuple[str, str]]`: the name and the reason of each device that could not be read |
| `.addresses` | `dict[str, tuple[IP, ...]]`: for each name of `.nodes`, the addresses that are known, IPv4 and IPv6 |
| `.neighbors_of(name: str)` | `list[str]`: the names one cable away |
| `.path(a: str, b: str)` | `list[str]`: the names from `a` to `b` with the fewest hops, both ends included; `[]` when there is no way |
| `.save(path: str)` | writes `.json`, `.csv` or `.dot`, chosen by the file ending |
| `.draw(path: str, title: str = "", ports: bool = True, addresses: bool = False, top: list[str] \| None = None)` | draws the network as a `.png` or an `.svg` and gives it as a `Picture` for a report. See [the drawing](#the-drawing) |
| `.tree(root: str \| None = None, ascii: bool = False)` | `str`: the network as a text tree. See [the topology as a text](#the-topology-as-a-text) |
| `Topology.read(text: str)` | `Topology`: read from such a text |

How the links are built:

- A cable seen from both ends is one link. Two cables between the same two devices are two
  links.
- Capitals do not count. A short name and a longer name that begins with it and a dot are one
  device: `access-sw2.example.net` is `access-sw2`. Two full names with different domains are two
  devices. When a short name fits two devices, such as `sw1` with `sw1.site-a.example.com` and
  `sw1.site-b.example.com`, there are three: Bogolang does not guess. A name that is an IPv4, an
  IPv6 or a MAC address is never cut: `192.0.2.5` and `192.0.2.6` are two devices.
- Two entries of your list with a short and a full name, such as `sw1` and `sw1.example.net`, and
  two different addresses are two devices, unless a neighbour announces for one of them the address
  of the other. They are two also when they share an address that says nothing: a link-local or a
  loopback address, `0.0.0.0` or `::`.
- A device is never one that it hears itself, but for a cable that loops back to it, seen from
  both ports.
- A device of your list that no neighbour names, or whose short name fits two, is looked for by
  its address, among the neighbours whose name starts with the same part. When that does not find
  one device, [a line on the error output](#two-names-that-may-be-one-device) can say that two may
  be one.
- When a neighbour announces its port in a form Bogolang cannot read, the two ends stay two
  one-sided links.
- A name asked of `.path` or `.neighbors_of` that is not a node stops the program with an error.
- `.addresses` holds first the `ip` of the `Device`, then what the neighbours announce for that name,
  each address once, link-local ones included. A name with no known address has `()`. No command
  more is sent for it, and `.save` does not write it.

```bogo
sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
sw2: Device = Device(name="access-sw2", ip=192.0.2.2, platform="iosxe")
t: Topology = topology([sw1, sw2])
print(t)
for k in t.links:
    print(k.a, k.a_port, "--", k.b, k.b_port)
print(t.path("access-sw2", "edge-rt1"))
print(t.failed)
t.save("topology.dot")
```

On the same saved outputs:

```
Topology(3 nodes, 2 links, 0 failed)
access-sw2 Gi1/0/49 -- core-sw1 Gi1/0/1
core-sw1 Gi1/0/48 -- edge-rt1 Gi0/0/0
['access-sw2', 'core-sw1', 'edge-rt1']
[]
```

`edge-rt1` is not in the list given to `topology`. It is a node because `core-sw1` sees it. The
file `topology.dot`:

```
graph topology {
  "access-sw2";
  "core-sw1";
  "edge-rt1";
  "access-sw2" -- "core-sw1" [taillabel="Gi1/0/49", headlabel="Gi1/0/1"];
  "core-sw1" -- "edge-rt1" [taillabel="Gi1/0/48", headlabel="Gi0/0/0"];
}
```

A `.dot` file opens in Graphviz and in several drawing tools. For a finished picture, use `.draw`.

`.path` counts hops in what CDP and LLDP see: cables, not routing. It is not the path a packet
takes. For that, see the route lookup on the
[planning, routes and access lists page](planning-routes-acl.md).

### The drawing

```bogo
sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
sw2: Device = Device(name="access-sw2", ip=192.0.2.2, platform="iosxe")
t: Topology = topology([sw1, sw2])
wide: Picture = t.draw("network.svg", title="Site A", top=["core-sw1"])
small: Picture = t.draw("network.png", ports=False, addresses=True, top=["core-sw1"])
```

- The ending of `path` chooses the kind. An `.svg` stays sharp at any size and its texts can be
  searched. A `.png` goes into a Word report.
- `title` is written over the drawing. `ports=False` leaves the port names out. `addresses=True`
  writes in each box the first IPv4 address and the first IPv6 address of `.addresses`. A
  link-local, multicast, loopback or unspecified address is passed over.
- The same network gives the same drawing, whatever the order of the devices. For an `.svg` even
  the bytes are the same, with one version of Bogolang.
- Drawing contacts nothing. With `--dry` and `--replay` the file is written, as with `.save`.

**`top` names the devices of the top row.** Without `top`, Bogolang puts the middle of the network
on top. On a small site that is often the distribution pair: your cores can stand under your
distribution switches, beside the access switches. Name your cores: `top=["core-sw1", "core-sw2"]`.
A name is written as in `.nodes`, to the letter. A name that is not in the drawing is an error.

How the devices are placed:

- The devices of `top` stand on the first row, in the order of their names. Every other device
  stands on the row of its number of hops to the nearest of them.
- Switches at the end of the network can stand one under the other, to keep the page narrow.
- Without `top`, a ring or a full mesh is drawn on a circle.
- Parts of the network with no link between them stand side by side, the largest first. Devices with
  no link at all come last.

A dashed box is a device that was asked and did not answer. A neighbour that is not in your list was
never asked, and has a full box.

What to know before you use a drawing:

- A drawing of more than 200 devices, or more than 40 inches wide or high, is made, and one line on
  the error output says that it is for a screen with zoom, not for paper.
- Port names can touch when many links meet. Boxes and lines are kept apart, but in a large full mesh a
  line can pass over a box. Then give `top` one device of the mesh.
- When the names in `top` stand at the edge of the network, or mix two sites, the drawing is high or its
  lines cross.
- A name of more than 40 signs is cut, for the eye only. Two long names that begin the same can look
  the same.
- The font of a `.png` has no Chinese, Japanese or Korean signs. Each one is drawn as an empty square,
  and one line on the error output says so. An `.svg` keeps the text.
- The `id` of a box in an `.svg` holds the name as it is, with its spaces.
- A cable whose two ends could not be matched is two links in `.links`, and two lines here.
- Drawings and charts wait for each other, also in `for ... parallel`. Give each turn a path of its own.

For a picture in a report, see [output, reports and mail](output-reports-mail.md).

### The topology as a text

`t.tree()` writes the topology as a text that a person can read, that a file can keep, and that
Bogolang can read back. So a plan of the network can be a plain file beside your programs, and a
program can say what differs between the plan and the live network.

| Command | Gives |
|---|---|
| `t.tree(root: str \| None = None, ascii: bool = False)` | `str`: the topology as a text tree. It prints nothing by itself |
| `Topology.read(text: str)` | `Topology`: what the text says. It takes the text, not a path |
| `compare(a: Topology, b: Topology)` | `TopologyDiff`: what differs. `a` is before, or the plan. `b` is after, or the live network |

None of them contacts a device.

```bogo
sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
sw2: Device = Device(name="access-sw2", ip=192.0.2.2, platform="iosxe")
t: Topology = topology([sw1, sw2])
print(t.tree("core-sw1"))
```

On the same saved outputs:

```
core-sw1
├─ Gi1/0/1 ── Gi1/0/49  access-sw2
└─ Gi1/0/48 ── Gi0/0/0  edge-rt1
```

How to read it:

- **One line is one link.** The left port is on the device above. The right port is on the device
  named on the line. Every link of `.links` is on one line, and nothing is left out in silence.
- `(*)` after a name: this device is shown in full on another line, above or below. A ring or a
  second cable is seen that way.
- `?` in the place of a port: the port is not known.
- The first line is `root`. The depth of a device is its number of hops from there. Without `root`,
  it is the device with the most links. That can be an access switch with many phones: then name
  your core.
- A part of the network with no link to the root follows after an empty line, as a tree of its own.
  A device with no link is a tree of one line.
- A name with a space, or with a sign that could be mistaken for one of the tree, stands in double
  quotes, such as `"Port 1"`. No name is cut or changed.
- `ascii=True` writes `|-`, `` `- `` and `--` in place of the box signs, for a file or a font that does
  not have them. `Topology.read` takes both forms.
- **IPv4 and IPv6 addresses are left out of the text.** So is `.failed`: look at it apart. The
  addresses are in `t.addresses`, and `.draw` can write them, of both families.

#### The plan and the live network

```bogo
from pathlib import Path


class Plan:
    @staticmethod
    def main(args: list[str]) -> None:
        sw1: Device = Device(name="core-sw1", ip=192.0.2.1, platform="iosxe")
        sw2: Device = Device(name="access-sw2", ip=192.0.2.2, platform="iosxe")
        live: Topology = topology([sw1, sw2])
        if not Path("plan.txt").exists():
            if live.failed:
                print("No plan was written. Not read:", live.failed)
                return
            Path("plan.txt").write_text(live.tree("core-sw1"))
        plan: Topology = Topology.read(Path("plan.txt").read_text())
        moved: TopologyDiff = compare(plan, live)
        print(moved)
        if moved.links_removed:
            print(len(moved.links_removed), "links of the plan are not seen")
```

The first run writes the plan. Every later run compares. When nothing moved it prints
`No difference.`. Else it prints, for example:

```
Links
  + access-sw9 Gi0/1 -- core-sw1 Gi1/0/5
  - access-sw2 Gi1/0/49 -- core-sw1 Gi1/0/1
  ~ access-sw3 Gi1/0/49 -- core-sw1 Gi1/0/2, now access-sw3 Gi1/0/49 -- core-sw1 Gi1/0/3
  ? access-sw4 Gi1/0/49 -- core-sw1 Gi1/0/4: seen before only. Not read after: access-sw4.
Devices
  + access-sw9
  - access-sw2
Not read
  after: access-sw4: timed out
```

- `+` is a link that is not in the plan, `-` a link of the plan that is not seen.
- `~` is one link whose port changed at one end. It is written only when each of the two links has
  one possible partner. Else you get a `-` and a `+`: Bogolang does not guess.
- `?` at the start of a line: a device of this link was not read, so nobody can say more.
- A `TopologyDiff` has `links_added`, `links_removed`, `links_changed` (pairs of before and after),
  `links_not_read`, `nodes_added`, `nodes_removed`, `failed_before` and `failed_after`. It is false
  only when nothing differs **and** every device was read.
- `GigabitEthernet1/0/1` and `Gi1/0/1` are the same port. Names are matched as
  [`topology` matches them](#topology), when only one device can be meant: `sw1.example.net` and `SW1`
  are the same device, `sw1.site-a.example` and `sw1.site-b.example` are two. An address as a name is
  matched whole, without regard to capitals.
- Addresses are not compared.

#### A plan written by hand

A plan can stand in the program too:

```bogo
plan: Topology = Topology.read("""
    # the two cores and the internet edge
    core-sw1
    |- Te1/1/1 -- Te1/1/1  core-sw2
    `- Gi1/0/48 -- Gi0/0/0  edge-rt1
""")
print(plan.tree())
```

- A line that starts with `#` is a comment. A comment after a link is not one.
- The signs at the left must be right, so that a damaged text is seen. `├─` is a line that another
  line of the same device follows, `└─` is its last line. Under a `├─` line stands a bar `│` in that
  column, under a `└─` line three spaces.
- **To add a link at the end of a group, change the `└─` above it to `├─`,** and the spaces under that
  line to bars when it has lines of its own.
- **A name that starts with `_` or `-` stands in double quotes**, such as `"_old-sw1"`. So does a name with
  a space.
- Between the parts of a line stand spaces. A tab there is an error.
- An empty line ends a tree.
- A line that does not fit is an error that names its number. Nothing is guessed, and nothing is
  given back from a text read in part.

#### What to know before you keep a text as the plan

- Look at `t.failed`, and at the lines on the error output, first. A device whose CDP answer could
  not be read, but whose LLDP answer was, is not in `.failed`: only a line on the error output says it.
- Write the file from the program, as above. `>` in PowerShell 5.1 writes UTF-16 and spoils the box
  signs, and `read_text()` cannot open such a file.
- **After you copy or edit a plan, look at `len(plan.links)`.** Most damage is refused, not all. When a
  line that holds others is lost, they can hang under the line above, with no error: in 4 to 24 % of
  the tries on made-up networks, by the shape of the network. A line written twice, moved, or
  exchanged with another, can do the same. The comparison then shows a link that was never there.
  But a plan that lost the line of a link also hides the later loss of that link.
- A name fits any longer name that begins with it and a dot. `SW1` in the plan and `sw1.site-b.example` in the network
  are one device, when nothing else fits. In a topology made by hand with two spellings of one device,
  when a device of that short name was not read, one link can be `-` and the other `?`.
- A failed device stands for its own site only. When `sw9.site-b.example` was not read, a lost link to
  `sw9.site-a.example` is a `-`, not a `?`.
- Who answers can change which devices are one. Your list says `sw1`, and two sites have one:
  `sw1.site-a.example.com` and `sw1.site-b.example.com`. When the only device that sees the second one
  fails, `sw1` can only be the first. The comparison then shows its cable as a `-`, although nothing
  moved. Write full names in your list, or see that the devices announce their addresses.
- A link between two devices that you did not give to `topology` is seen by nobody. In a plan it is
  always missing.
- Never compare two texts line by line: one lost cable can move many lines. `compare` says one.
- In a mail or in a Word report the signs stand under each other only in a font of equal widths.
- The text is for the eye up to a screen or two. A full mesh is almost only `(*)` lines. For a large
  network use [the drawing](#the-drawing).

### Two names that may be one device

`topology` can print one line like this on the error output:

```
topology(): 'sw1.mgmt.example.net' and 'sw1.example.net' may be one device. Nothing in the answers shows that they are, so they are kept as two.
```

Your list says `sw1.mgmt.example.net`, a neighbour says `sw1.example.net`, and no neighbour announces
the address of your list. The line is no error: the two can well be two devices. There is one line for
each `topology`, and it can end with `3 more pairs are like this.` Look at `t.nodes` for the others.
The names in the line are those of `t.nodes`, and two devices count as one pair, whatever number of
names they have.

- If they are two devices, there is nothing to do.
- If they are one, write in your list the name that the device announces, here `sw1.example.net`. The
  saved answers of `--replay` and your snapshots go by the name of the list, so save them again.

Some cases cannot be told from the answers:

- **A short name can be joined with the same name of another site.** Your list says `core`, for site A.
  Nobody announces its full name, and `dist` hears `core.site-b.example.com`: you get one `core`, with
  the cable to `dist`. The same comes when `core` hears `core.site-b.example.com` itself and `dist`
  hears `core.site-c.example.com`: `core` is then taken for the one of site C. Full names in your list
  avoid both.
- **One device can stand twice with no line.** This comes when your list and your neighbours both use
  two domains, as in the middle of a change of domain: your list holds `sw1.old.example.com` and
  `sw2.new.example.com`, the neighbours say `sw1.new.example.com` and `sw3.old.example.com`. It also
  comes when a device gives one domain by CDP and another by LLDP. A device that announces the
  address of your list is found.
- **A cable can stand twice** when its device does: once from each name.
- **A device that hears itself** under a longer form of its name is two devices, when it sees the loop
  from one port only, or when the port is looped onto itself. And two devices joined only by crossed
  cables, `Gi1/0/1` to `Gi1/0/2` and `Gi1/0/2` to `Gi1/0/1`, look like one device with a loop, when
  one name is the beginning of the other: `core` and `core.site-b.example.com`. When your list holds a
  device twice, each entry is judged by what it hears itself.
- **The same address at two sites** can join two devices, when their names start with the same part.
- **Two devices of your list can both fit one announced device**, when that one announces the address
  of both. When both are looked for by their address and hear each other, neither is taken for it, and
  one of them can stand twice. Give each its own address in your list.
- **An address and a name are two devices**: `192.0.2.5` and `sw5.example.net`, also when `sw5` announces
  that address. So are two spellings of one address, `2001:db8::5` and `2001:db8:0::5`. No line comes
  for a pair with an address in it. A device that your list holds as `192.0.2.5` and as
  `192.0.2.5.example.net` counts as a name.
- **`core.1` fits `core.1.2`**, and `192` fits `192.0.2.5.example.net`: a name with a dot is read as a
  name and a domain.
- **The same name on two devices is one device.**

## Limits

- Log events, neighbours and topology have read a few Cisco devices and two virtual Junos
  switches. Other releases and platforms may write time
  stamps and port names in forms the tests do not have.
- A neighbour seen by CDP under its address and by LLDP under its name gives two nodes.
- When one protocol gives two entries for one device on one port, `neighbors` keeps the first. The
  address of the other is lost, and `topology` cannot find a device by it.
- No Ethernet switch on NX-OS was read for real. Their outputs in the tests were written for
  the tests. On a Fibre Channel switch on NX-OS the CDP answer could not be read; it is said
  on the line above. One AireOS controller (8.5) gave its neighbours. See [not proven](not-proven.md).
- An NX-OS neighbour often carries a serial number in its name. After a name with a domain, such as
  `n9k.example.net(FDO1)`, it is left out when names are matched. After a name without a domain,
  `n9k(FDO1)`, it is not: that name does not match `n9k` and becomes an extra node.
