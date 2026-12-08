# Devices and sessions

This page covers how a program reads network devices: the inventory, stored logins, read-only
SSH sessions and their tables, loops over many devices, SNMP, backups, snapshots, the run
record, and saved outputs for `--replay`. It ends with the table of what works on which
platform.

Examples: [`device_table`](../examples/device_table), [`backup_diff`](../examples/backup_diff),
[`snapshot_compare`](../examples/snapshot_compare).

## Device

```
class Device(*, name: str, ip: IP, platform: str = 'ios', role: str = '', site: str = '', extra: dict[str, str] | None = None)
```

A device is a name, an address and a platform word. Every field is given by name. Two devices
with the same name are the same device.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe", role="core", site="north")
print(sw.name, sw.ip, sw.platform, sw.extra.get("trunk", ""))
```

## inventory

```
inventory(path: str) -> list[Device]
```

Reads a device list from a `.csv`, an `.xlsx` (its first sheet), a `.yaml` or a `.yml` file.

- `name` and `ip` are required. `platform`, `role` and `site` are optional; with no platform
  the device is `ios`.
- Every other column goes to `d.extra`, as text: `d.extra["trunk"]`.
- Column names are read in small letters. Empty rows are skipped.
- A platform word that other tools write is understood: `cisco_ios` is `ios`, `cisco_xe` is
  `iosxe`, `cisco_asa` is `asa`, `cisco_nxos` is `nxos`, `cisco_wlc` is `aireos`,
  `juniper_junos` and `juniper` are `junos`. A device of another maker that the SSH package
  knows becomes `netmiko:NAME`, for example `arista_eos` becomes `netmiko:arista_eos`.
- A platform word that is neither is kept as written. The list is read, and that device is
  refused when a session to it opens, with the list of known platforms. `inventory_api` does
  otherwise: it gives such a device the platform `ios`, and writes one line on the error output
  that names the words it did not know ([apis-platforms.md](apis-platforms.md)).
- Two columns choose a stored login: `login` for SSH and `snmp` for SNMP. With no such
  column, the profile `default` is used.

```
name,ip,platform,role,site,login
core-sw1,192.0.2.11,iosxe,core,north,
edge-rt2,192.0.2.12,iosxe,router,north,
access-sw3,198.51.100.23,ios,access,south,branch
```

A YAML file is a list of devices (`- name: core-sw1` then `ip: 192.0.2.11` on the next line),
or a mapping whose `devices` key holds that list.

A mistake names the file, the row and the column: an empty name, a name used twice, an `ip`
that is not an address, a missing `name` or `ip` column, a file with no devices.

## Logins

A login is never written in a program or in a file. It is kept in the protected store of the
operating system, under a profile name, by the command `bogo login`:

```
bogo login                 the profile "default"
bogo login branch          the profile "branch"
bogo login --snmp default  an SNMP login: version 2c with a community, or 3 with user, auth and priv
bogo logout branch         remove it
```

`bogo login` asks for the user, the password and the enable secret (empty when there is none).
A device uses the profile named in its `login` column. When no login is stored and a person is
at the keyboard, the program asks once per profile and keeps the answer for the rest of the
run. With no keyboard it stops and says which `bogo login` to run.

In a program a password is a `Secret`: it prints as `<secret>`, cannot be put in device text
or a template, and only `.reveal()` gives the text.

## Sessions

```
ssh(d: Device, via: Device | None = None) -> Session
```

`ssh(d)` opens a read-only session. Use it in a `with` block, so it is always closed.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
with ssh(sw) as s:
    out: Output = s.show("version")
    print(out.lines[0])
    if "uptime" in out:
        print("the answer holds an uptime")
```

| On a `Session` | Result |
|---|---|
| `s.show(command)` | `Output`. The word `show` is added when it is missing: `s.show("version")` sends `show version` |
| `s.run(command)` | `Output`. The command is sent as written |

| On an `Output` | Result |
|---|---|
| `.text` | The answer as one text. `str(out)` is the same |
| `.lines` | The answer as a list of lines |
| `.table()` | `list[Row]`, the answer read as a table |
| `text in out` | True when the answer holds this text |

### Sessions are read-only

A session refuses every command that could change the device, with a `PermissionError` that
says why:

- On every platform but Junos a command must start with `show`, `ping`,
  `traceroute`, `dir` or `more`, written in full: `sh run` is refused.
- On Junos a command must start with `show`, `ping`, `traceroute`, `file list` or `file show`.
  After a `|` only `match`, `except`, `count`, `find`, `last`, `display` and `no-more` are
  accepted. A `ping` that names no `count` gets `count 5`, because a Junos ping does not end by
  itself.
- A pipe to `redirect`, `tee` or `append` is refused: it writes a file on the device.
- On `nxos` and on each `netmiko:NAME`, a `>` or `>>` outside a double-quoted string is
  refused, because there it can write the answer to a file. A `>` inside double quotes is
  accepted: `| grep "a>b"`. On those platforms a command with a `>` and a quoted string that is
  never closed is refused too. On `ios`, `iosxe`, `asa` and `aireos` a `>` is a plain sign. The
  message:

```
'show running-config > bootflash:x.txt' was refused: on nxos a '>' can write a file on the device, and a session is read-only. To search for the sign itself, put the pattern in double quotes.
```

- A command with a line break is refused: it could hide a second command.

A change belongs in a `change` block, see [changes.md](changes.md).

A refused command is sent nowhere, but it is a line of the run record, marked as failed with
the reason, so the record shows what the program tried.

These rules stop accidents. They are not a security wall: the real limit is what the device
account may do.

### When the device refuses a command

A command can pass the rules above and still be refused by the device, for a wrong word or an
interface that does not exist. The device then answers with its own mark, such as:

```
                    ^
% Invalid input detected at '^' marker.
```

Bogolang sees the mark only at the start of the answer: a line of `^` signs may come first,
then a line that starts with `% Invalid input`, `% Invalid command` (the words of NX-OS),
`% Incomplete command`, `% Ambiguous command`, `% Unknown command` or `% Unrecognized command`
(on ASA after `ERROR:`). On Junos the line
starts with `syntax error`, `unknown command`, `missing argument` or `error:`. The same words
further down an answer, in a log line for one, are part of the answer.

When the device refuses a read:

- the run record marks the line as failed, with the answer of the device as its error;
- the program writes one warning on the error output, with the device, the command and the
  answer:

```
warning: core-sw1 refused 'show interfaces Gi9/9/99': % Invalid input detected at '^' marker.
```

- the value returned does not change: `.text` holds the answer, and `.table()` gives what it
  gives for that text, often an empty list. A program that ran before keeps running. Test
  `out.text` when an empty table would mislead.

With `--replay` the same happens from the saved answer. `neighbors` and `topology` write no
such warning: they say it in their own line, and the run record line is still failed.

### When a session cannot open

A device that does not answer, or refuses the login, gives Bogolang's own error. It names the
device, its address and the port, and says how long it waited. It never holds the login.

| What happened | Error |
|---|---|
| No answer in time | `TimeoutError`: `core-sw1 (192.0.2.11, port 22) did not answer: no session after 10.0 seconds.` |
| The login was refused | `PermissionError`: `core-sw1 (192.0.2.11, port 22) refused the login, after 1.2 seconds. Check the login stored for it.` |
| The enable password was refused | `PermissionError` |
| Anything else, such as a closed port | `ConnectionError`, with the reason given by the system |

The run record gets one failed line, with the command `ssh` and the same message. Through a
jump host, a jump host that fails names itself in the message. Catch the kinds above to go on
with the other devices; a `parallel` loop already does, see below.

Once the session is open, each command waits up to 10 seconds for the end of its answer. A
device that takes longer stops the program with `TimeoutError: The device did not finish its
answer to 'COMMAND' in time.` A line of a change on Junos waits up to 120 seconds.

### Tables and rows

`.table()` reads the answer with the public TextFSM templates (`ntc_templates`) for the
platform of the device. Each row is a `Row`. `row.version` and `row["version"]` give the same
text. `row.columns` lists the column names.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
with ssh(sw) as s:
    v: Row = s.show("version").table()[0]
print(v.hardware, v.version, v.uptime_days)
```

- A column name that the table does not have is an error when the program runs, and the
  message lists the columns that exist.
- A command with no known layout gives a `ValueError`; `.text` and `.lines` still hold the
  answer. So does an answer the known layout cannot read, such as a line of a newer release
  that the public template does not know.
- A `Row` can be made by hand for a test: `Row({"vlan_id": "10", "status": "active"})`.
- The columns are those of the public templates, read as they are. Three of their readings of
  `show version` to know: on IOS-XE 3 the column `version` holds the number of the inner IOS
  (such as `15.5(2)S3`), not the release of IOS-XE (`03.15.03.S`); on a stack, `hardware` and
  `serial` hold the values of all the members in one text, with a space between; on `asa`
  the column `failover` is the line of the licence, not the state of the pair.

### What a session sends by itself

The SSH package (netmiko) sends a few lines of its own when a session opens and when it
closes. They set the terminal for the session only, never enter configuration mode, and are
not lines of the run record: the record holds what the program asked.

| Platform | At login | At the end |
|---|---|---|
| `ios`, `iosxe` | `terminal width 511`, `terminal length 0`, then `enable` and the stored enable password when the login does not land in enable mode | `exit` |
| `asa` | `show curpriv`, `enable` and the stored enable password, `terminal pager 0` | `exit` |
| `nxos` | `terminal width 511`, `terminal length 0` | `exit` |
| `aireos` | `config paging disable` | `config paging enable`, `logout` |
| `junos` | `set cli screen-width 511`, `set cli complete-on-space off`, `set cli screen-length 0` | `exit` |

On `asa` the package would also set `terminal width 511`, which it does in configuration mode.
Bogolang turns that step off: a read-only session never enters configuration mode. The ASA then
keeps its own terminal width: 80 columns, unless its configuration holds a `terminal width`
line. With 80, a long line of an answer can come back wrapped; this was not tried. Put
`terminal width 511` in the configuration of the firewall once, by hand. A test drives the package's own code for each platform and fails
if `configure terminal` is ever written, so a later version of the package cannot bring such a
step back unseen.

### The jump host

`ssh(d, via=jump)` logs in to the jump host with its own login, then opens the session to the
device through it.

```bogo
jump: Device = Device(name="jump1", ip=198.51.100.5, extra={"login": "jump"})
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
with ssh(sw, via=jump) as s:
    print(s.show("clock").text)
```

The jump host must be an SSH server that allows forwarding: a Linux server does, a Cisco
device does not, and the error says so. An unknown host key is accepted, for the jump host as
for the device. With `--replay` it is not contacted. It was tried once for real: a Linux server
as the jump host and one switch behind it, which showed the address of the jump host as the
source of the session.

### The console port

`serial(port_name, speed=9600, platform="ios", login="default")` gives the same read-only
`Session` over a console port, such as `COM3` or `/dev/ttyUSB0`. It works on `ios` and
`iosxe`: the SSH package has no console driver for the other platforms. A console that asks
for no login works. It was never tried on a real console.

## Many devices: for ... parallel

```bogo
devices: list[Device] = inventory("devices.csv")
for d in devices where d.role != "router" parallel 10:
    with ssh(d) as s:
        print(f"{d.name}: {s.show('clock').text.strip()}")
for f in last_failures():
    print(f"{f.item} failed: {f.kind}: {f.error}")
```

`where` skips the items for which its test is false. `parallel 10` runs the block for up to ten
items at the same time.

- What one run prints is held and shown as one piece, in the order of the list.
- A variable given a value inside the block belongs to that one run. A list from outside can be
  added to.
- `break` and `return` are refused by the check. `continue` skips the current item.
- An error in one run stops that run only. After the loop, `last_failures()` gives a
  `Failure` for each item that failed, with `.item`, `.kind` (the kind of error) and `.error`
  (its text).
- When the program never calls `last_failures()`, the failures are printed at the end and
  `bogo run` ends with a failure code. Here under `--replay`, with no saved output for one of
  two switches:

```
1 item(s) of a parallel loop failed:
  sw2: RuntimeError: Replay mode has no saved output for 'show vlan brief'. The file needed is ...\saved\sw2\show_vlan_brief.txt.
Call last_failures() after the loop to handle them in the program.
```

## SNMP

```
snmp_get(d: Device, oid: str, timeout: Duration = 2s) -> SnmpValue
snmp_walk(d: Device, oid: str, timeout: Duration = 2s) -> list[SnmpValue]
```

Read-only. An OID is written in numbers; a MIB name is refused with an example.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, extra={"snmp": "monitor"})
name: SnmpValue = snmp_get(sw, "1.3.6.1.2.1.1.5.0")
states: list[SnmpValue] = snmp_walk(sw, "1.3.6.1.2.1.2.2.1.8")
up: int = sum(1 for v in states if v.number == 1)
print(f"{name.text}: {up} of {len(states)} interfaces up")
```

- An `SnmpValue` has `.oid`, `.kind`, `.text` and `.number`. The kinds are `integer`,
  `counter`, `gauge`, `timeticks`, `text`, `bytes`, `oid` and `ip`. `.number` on a value that
  is not a number is an error.
- `snmp_get` on an OID the device does not have raises `LookupError`. Under `--replay`, an
  OID with no saved value raises `RuntimeError`, which names the file and the line needed.
  `snmp_walk` gives an empty list.
- The login comes from `bogo login --snmp PROFILE`, chosen by the `snmp` column. Version 3
  passwords shorter than 8 characters are refused. A community or a password never appears in
  a message or in the run record.

Tried on a real device: version 3 with SHA and AES. Version 2c was not tried.

## Backup and diff

```
backup(d: Device) -> Config
load_config(path: str, platform: str = 'ios') -> Config
diff(a: Config, b: Config) -> ConfigDiff
```

`backup(d)` reads the configuration with the command of the platform (`show running-config`,
`show run-config commands` on AireOS, `show configuration` on Junos) and gives a `Config`.
`cfg.save(path)` writes it to a file, and `load_config` reads a saved file back with no device.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
fresh: Config = backup(sw)
old: Config = load_config("backups/core-sw1.cfg", platform="iosxe")
changes: ConfigDiff = diff(old, fresh)
if changes:
    print(changes)
    fresh.save("backups/core-sw1.cfg")
```

`diff` compares section by section. Each line is shown with its section in front, `-` for a
removed line and `+` for an added one. A section that only moved is not reported, and neither
are the `!` lines and the byte count IOS writes on top. On two Junos configurations it compares
their `set` lines. With no change, a `ConfigDiff` is false and prints `No difference.`.

From [`backup_diff`](../examples/backup_diff), run with `bogo run --replay saved
backup_diff.bogo`:

```
core-sw1: 4 lines removed, 7 added, in 5 sections
    - interface GigabitEthernet1/0/2 / switchport trunk allowed vlan 10,20
    - interface GigabitEthernet1/0/3 / description spare
    - interface GigabitEthernet1/0/3 / shutdown
    - ip http server
    + vlan 30
    + vlan 30 / name CAMERAS
    + interface GigabitEthernet1/0/2 / switchport trunk allowed vlan 10,20,30
    + interface GigabitEthernet1/0/3 / description camera recorder
    + interface GigabitEthernet1/0/3 / switchport access vlan 30
    + interface GigabitEthernet1/0/3 / switchport mode access
    + ntp server 198.51.100.11
edge-rt2: no change
```

A backup holds the secrets of the device. Keep the files as carefully as the devices. What a
`Config` can do beyond this is on [config-audit-templates.md](config-audit-templates.md).

## Snapshot and compare

```
snapshot(d: Device) -> Snapshot
compare(a: Snapshot, b: Snapshot) -> SnapshotDiff
load_snapshot(path: str) -> Snapshot
```

`snapshot(d)` opens one session and reads the routes, the neighbours, the interfaces and the
configuration. Take one before a piece of work and one after, then compare them.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
before: Snapshot = snapshot(sw)
before.save("core-sw1-before.json")
old: Snapshot = load_snapshot("core-sw1-before.json")
moved: SnapshotDiff = compare(old, snapshot(sw))
print(moved)
print(len(moved.routes_added), len(moved.interfaces_changed))
```

- The work between the two often outlasts one run, so `s.save(path)` writes a snapshot to a
  JSON file and `load_snapshot(path)` reads it back. The file holds the configuration.
- A `SnapshotDiff` has `routes_added`, `routes_removed`, `neighbors_added`,
  `neighbors_removed`, `interfaces_added`, `interfaces_removed`, `interfaces_changed` (pairs of
  before and after) and `config` (a `ConfigDiff`). It is false when nothing moved.
- What changes by itself is not compared: route age, hold times, metrics, uptimes. A route is
  the same route when its VRF, protocol, network, prefix length and next hop are the same.
- A thing the platform does not have is an empty list: no routes on AireOS, no neighbours on
  an ASA. Neighbours come from CDP, and from LLDP on Junos. The routes are those of the global
  table.
- Two snapshots of two different devices are refused.

The output of [`snapshot_compare`](../examples/snapshot_compare) under `--replay` lists each
route, neighbour, interface and configuration line that moved, by section, and `No difference.`
for a device where nothing moved.

## The run record

Every command the program sends to a device is one line of the run record (the terminal
settings the SSH package sends by itself are not, see above): SSH commands, SNMP calls, the
lines of a change block, and the reach commands of [reach.md](reach.md). A session command that
the read-only rules refused is a line too, marked as failed, and so are a command the device
refused and a session that could not open (above). Each line holds the
device, the command, the start time in local time and in UTC, how long it took, whether it
worked, and the error. Secrets never enter it.

```
bogo run --record device_table.bogo                  print it on standard error at the end
bogo run --record-file run.csv device_table.bogo     write it to a CSV file with a header
```

From `device_table` under `--replay saved --record`:

```
device      command       start_local                start_utc                  seconds  ok    error
core-sw1    show version  2026-11-20T18:04:33+01:00  2026-11-20T17:04:33+00:00  0.00     True
edge-rt2    show version  2026-11-20T18:04:33+01:00  2026-11-20T17:04:33+00:00  0.00     True
access-sw3  show version  2026-11-20T18:04:33+01:00  2026-11-20T17:04:33+00:00  0.00     True
```

## Saved outputs: --replay and --save-replay

`bogo run --save-replay FOLDER` keeps each answer of a device in a file.
`bogo run --replay FOLDER` reads those files back and connects to nothing: no SSH session, no
SNMP packet, no jump host. `bogo test` does the same with the folder `replay` beside the file
(or `tests/replay` in a project), or `saved` when there is no `replay`.

| What | File |
|---|---|
| A session command | `FOLDER/DEVICE/COMMAND.txt`, the command in small letters with each run of other signs written `_`: `show running-config` is `show_running_config.txt` |
| SNMP values | `FOLDER/DEVICE/snmp.txt`, one value per line: OID, kind and text, separated by tabs |
| Reach commands | `FOLDER/reach/...`, see [reach.md](reach.md#saved-answers---replay-and---save-replay) |

One command has one file. A program that reads the same command several times, in a loop
with `every` or `wait until` for one, saves only the last answer, and a replay gives that last
answer each time. A replay cannot give a command answers that change from one read to the
next.

The files are plain text, so a test can use an output written by hand. A missing file stops
the command and names the file needed:

```
RuntimeError: Replay mode has no saved output for 'show running-config'. The file needed is ...\saved\core-sw1\show_running_config.txt.
```

## Junos

The platform word is `junos`; an inventory may write `juniper_junos` or `juniper`. A line
written `netmiko:juniper_junos` keeps sessions only.

- `backup` sends `show configuration` and keeps the form with braces.
- `snapshot` and `routes` read the XML answers of Junos (`| display xml`), not text columns.
  Neighbours come from LLDP: Junos has no CDP. A route protocol is the word Junos writes, such
  as `Static`, `Direct` or `OSPF`.
- The configuration object works on paths ([config-audit-templates.md](config-audit-templates.md)),
  and the `change` block on the commit model of Junos ([changes.md](changes.md#changes-on-junos)).

The readers were built against the answers of a virtual Junos switch of one release
(26.2R1.7), and the `change` block was tried on such a switch. No physical Junos device was
used. `optics` was not tried: it needs a device with a transceiver.

## What works on which platform

The table is `bogolang/platforms.py`. A function used on a platform that does not have it
is refused with one sentence that lists the platforms that do. Two functions do not read that
table: `logs()` checks no platform, and RESTCONF keeps its own list (`iosxe` and `nxos`).

| | `ios` | `iosxe` | `asa` | `nxos` | `aireos` | `junos` | `netmiko:NAME` |
|---|---|---|---|---|---|---|---|
| `ssh`, `show`, `run`, saved outputs | yes | yes | yes | yes | yes | yes | yes |
| `serial` | yes | yes | | | | | |
| `backup` | yes | yes | yes | yes | yes | yes | |
| `snapshot` | yes | yes | yes, no neighbours | yes | yes, no routes | yes | |
| `routes` | yes | yes | yes, no `vrf` | yes | | yes | |
| Neighbours by CDP | yes | yes | | yes | yes | | |
| Neighbours by LLDP | yes | yes | | yes | | yes | |
| `optics` | yes | yes | | | | yes | |
| Configuration object, `audit` | yes | yes | yes | yes | | yes | |
| `acl` test | yes | yes | | | | yes | |
| `change` block | yes | yes | yes | yes | | yes | |
| Device timer (`revert_after`) | yes | yes | | | | yes | |
| `logs` (no check: `show logging`, on Junos `show log messages \| no-more`) | yes | yes | yes | yes | yes | yes | yes |
| `restconf` | | yes | | yes | | | |

`netmiko:NAME` is a device of another maker, named as the SSH package (netmiko) names it, such
as `netmiko:arista_eos`. It gets sessions, `show`, `run` and saved outputs, and `logs()`, which
checks no platform and sends `show logging`. Nothing else.
Neighbours and optics are on [logs-topology.md](logs-topology.md) and
[telecom-optics.md](telecom-optics.md).

## Not proven

Tried on real devices: one IOS-XE 17.8.1 switch for `show version`, SNMPv3, snapshots, and
the route, log and neighbour readings; one IOS-XE 03.06 access switch for a change; a virtual
Junos switch for Junos. Then, with version 0.1.1, four Cisco devices read only: a Catalyst
9300 on IOS-XE 17.3, a Catalyst 9500 on IOS-XE 17.8, an ISR 4431 on IOS-XE 16.3 and a
Catalyst 3560CX on IOS 15.2. Sessions and tables, `backup`, the configuration object,
`audit`, `snapshot` and `compare`, `routes`, `neighbors`, `topology`, `logs` and a `parallel`
loop ran on them, and each run again on its saved answers. A device that offers only old SSH
(SHA-1 key exchange) opened and answered. Then fourteen more, read only, one for each model and
release: IOS 15.2 and 15.7 (3560CX, 2921, 3945, VG310), IOS-XE 3.6, 3.15 and 3.16 (4500-E,
ISR 4331), 16.6, 16.9 and 16.12 (ISR 4331, a C9500 pair, a 3850 stack), 17.3 and 17.6 (C9500);
every value read and every count of rows equalled the raw answer. A wireless controller on
AireOS 8.5: the system facts, the access points, the neighbours, the backup. The jump host: a
Linux server and one switch behind it. An ASA 9.12 firewall: tables, the backup (equal, line for line, to an older copy), the
configuration object; after the cure of the terminal width (above) its log showed one line,
`terminal pager 0`, and no long line came back cut (its own configuration held `terminal width 511`). The change cases, with the device timer on IOS-XE 17.3 and without one on the ASA: see
[changes.md](changes.md#not-proven).

`nxos` met one kind of device only: a Fibre Channel switch (MDS 9222i, NX-OS 6.2). It is proven
there for sessions, the backup (whole), the search of the configuration as text, `show version`
as a table (its model column is empty) and the change block. The readers were written for the
Ethernet switches of the family and do not apply to a Fibre Channel switch: `snapshot` and
`routes` stop with the `ValueError` of an answer no layout reads; the configuration object
reads no host name (`switchname`), lists a port twice when the device writes its stanza
twice, and does not read `switchport description`. The readers are not proven on an Ethernet
switch on NX-OS, and their outputs in the tests were written by hand.

Never tried on real equipment: the console port, an Ethernet switch on NX-OS, Junos on real
hardware, and `optics`. See [not-proven.md](not-proven.md).
