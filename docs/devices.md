# Devices and sessions

This page covers how a program reads network devices: the inventory, stored logins, read-only
SSH sessions and their tables, loops over many devices, SNMP, backups, snapshots, the run
record, and saved outputs for `--replay`. It ends with the table of what works on which
platform.

Examples: [`device_table`](../examples/device_table), [`backup_diff`](../examples/backup_diff),
[`snapshot_compare`](../examples/snapshot_compare), [`dual_stack`](../examples/dual_stack).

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

The address may be an IPv6 one, written `ip"..."`. A session to that device then goes over IPv6.
That was tried only to this computer, never to a device
([not-proven.md](not-proven.md#devices-and-sessions)).

```bogo
sw6: Device = Device(name="core-sw6", ip=ip"2001:db8::16", platform="iosxe")
print(sw6.name, sw6.ip, sw6.ip.version)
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
core-sw6,2001:db8::16,iosxe,core,north,
```

An `ip` of either family is read; in a file it is written plain, with no `ip"..."`.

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
run. With no keyboard it stops and says which `bogo login` to run. An input that ends before
the login is typed counts as no keyboard.

In a program a password is a `Secret`: it prints as `<secret>`, cannot be put in device text
or a template, and only `.reveal()` gives the text.

## Sessions

```
ssh(d: Device, via: Device | None = None, strict: bool = False) -> Session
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
| A host key refused, with `strict=True` | `HostKeyError`, a kind of `ConnectionError`: see [Host keys](#host-keys) |

The run record gets one failed line, with the command `ssh` and the same message. Through a
jump host, a jump host that fails names itself in the message. Catch the kinds above to go on
with the other devices; a `parallel` loop already does, see below.

Once the session is open, each command waits up to 10 seconds for the end of its answer. A
device that takes longer stops the program with `TimeoutError: The device did not finish its
answer to 'COMMAND' in time.` A line of a change on Junos waits up to 120 seconds.

### Host keys

An SSH server shows a key when a session opens, so that the client can tell it is the right
machine. By default Bogolang accepts any key, as it always did. With `strict=True` the key must
be known, or the session is refused before any login is sent:

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
try:
    with ssh(sw, strict=True) as s:
        print(s.show("clock").text)
except HostKeyError as e:
    print(e.case, e.device, e.address)
```

With a jump host, `ssh(sw, via=jump, strict=True)`, the key of the jump host and the key of the
device must both be known. The device is never contacted when the jump host is refused.

**Where the keys are read.** Known keys are read from one file only: `known_hosts` in the folder
`.ssh` of the home, the file the OpenSSH client keeps (on Windows
`C:\Users\NAME\.ssh\known_hosts`). The home is the one Python reads: on Linux `$HOME`. Under
some `sudo` setups it is not the home OpenSSH uses. The file is read each time a session opens.
Bogolang never writes it.

**How to make a key known.** Connect once with OpenSSH from the same computer, check the
fingerprint it shows with the owner of the device, and answer `yes`:

```text
ssh 192.0.2.11
ssh -J 198.51.100.5 192.0.2.11
```

The second line is for a device behind the jump host 198.51.100.5. When a key has changed and the
new one is right, remove the old one first with `ssh-keygen -R 192.0.2.11`. An older device whose
key OpenSSH 8.8 or later refuses may need `ssh -o HostKeyAlgorithms=+ssh-rsa 192.0.2.11`, and
sometimes a `KexAlgorithms` option as well.

**The cases.** `e.case` says which one. The message says which host, what happened and what to do.

| `case` | When | Sent to the host |
|---|---|---|
| `unknown` | No key is known for its address, or the file is missing or cannot be read | Nothing |
| `two keys` | The file holds two different keys of one type for it | Nothing |
| `no key` | The platform runs over Telnet or a serial line (a `netmiko:` name with `_telnet` or `_serial`): there is no key to check | Nothing |
| `changed` | It offered a key of a known type, and that key is another | The opening only, no login |
| `other type` | It offered no key of the types known for it | The opening only, no login |
| `revoked` | It offered a key that a `@revoked` line of the file names | The opening only, no login |

For example:

```text
HostKeyError: The host key of core-sw1 (192.0.2.11, port 22) is not known, and this session checks host keys. Nothing was sent to it. Known keys are read from /home/eng/.ssh/known_hosts only. To make its key known, connect once with OpenSSH from this computer, check the fingerprint it shows with the owner of the device, and answer yes: ssh 192.0.2.11
```

`changed`, `revoked` and some `other type` messages show the fingerprint of the key offered, in
the form `SHA256:...` that OpenSSH shows. A `HostKeyError` is a `ConnectionError`:
`except ConnectionError` and a `parallel` loop treat it as any session that could not open, and
the run record gets one failed line `ssh` with the same message. Through a jump host, the line is
the device's, and the message names the jump host when it is the one refused. `retry` tries it
again as any failed opening, though a key the file does not hold will not change by trying again.

Under `strict=True` Bogolang offers the server only the key types the file knows for it. So a
device known by an `ssh-rsa` line is still reached when the server prefers another type of key.

**What it covers.** `strict=True` covers the session it opens, and a `change` block on that
session: `change on ssh(sw, strict=True):`. The key is checked once, when the session opens.
Outside a project with the rule below, a built-in command that opens its own session from a
`Device`, such as `backup(sw)`, does not check host keys. `serial(...)` has no host key and no
`strict`. A session a program opens itself with a Python package is not covered. With
`--replay` nothing is contacted and the file is not read.

**The rule of a project.** A line in `bogo.toml`, under `[project]`, makes every session of the
project check host keys:

```text
[project]
name = "linkcheck"
edition = "2027"
engine = "3.15"
strict_host_keys = true
```

Then every session that `ssh` opens is strict, with or without `strict`, and so is every
built-in command that opens its own session (`backup`, `snapshot`, `routes`, `logs`, `optics`,
`topology`, `neighbors`, `audit`) and every `change` block on a `Device`. A written
`strict=False` is refused by the check (rule 10.8 of the
[language reference](language-reference.md)); a `strict=False` the check cannot see, such as a
value computed when the program runs, is made strict. The rule holds for `bogo run` and
`bogo shell` in the project, and for a program packed from it with `bogo pack`, on whatever
computer it runs, with the `known_hosts` of that computer's user. A variable
`BOGO_STRICT_HOST_KEYS` that you set yourself decides nothing there: Bogolang sets it from
`bogo.toml`. With `--replay` and in `bogo test` nothing is contacted, so the rule changes
nothing. The rule needs Bogolang 0.3.0: an older Bogolang ignores the line and checks nothing.
It stops a plain `strict=False`, not a session a program opens itself with a Python package,
nor a program that sets out to go around it. A program that starts `bogo run` itself on a file
of another project runs that file under the other project's rule.

**NETCONF.** `netconf` ([its page](apis-platforms.md#netconf)) has no `strict` argument. It checks
host keys in a project with the rule above, and accepts any key elsewhere. It uses port 830, and a
key is known for one port: in the file its line starts with `[192.0.2.11]:830`, or
`[2001:db8::11]:830` for an IPv6 address. The line that `ssh` made on port 22 counts only for
`netconf(..., port=22)`, even when the device has one key for both ports. To make the key known,
connect once with OpenSSH to the port of NETCONF. The second line is for a device behind the jump
host 198.51.100.5, whose own key is the one of port 22:

```text
ssh -p 830 192.0.2.11
ssh -J 198.51.100.5 -p 830 192.0.2.11
```

To remove an old one: `ssh-keygen -R "[192.0.2.11]:830"`. The cases are those of the table above, but
for `no key`. The failed line of the run record is `netconf`. No temporary copy of the known keys
is made.

**Limits.**

- A host is found by its address only, as written in the file: no host name, no pattern (a line
  with `*`, `?` or `!` is skipped), no zone such as `%eth0`. A hashed name is read; a hashed IPv6
  name is found only when OpenSSH wrote it in the short lower-case form, such as `2001:db8::1`.
- No certificate: a `@cert-authority` line is skipped. A host that OpenSSH trusts through such a
  line is `unknown` to Bogolang, and `ssh ADDRESS` does not help, since OpenSSH then asks nothing
  and writes no line. Such a host needs a plain key line of its own in the file.
- A `@revoked` line revokes its key for every host, whatever names it holds.
- A line Bogolang cannot read is skipped, never trusted. A `@revoked` line it cannot read
  revokes nothing.
- Two different keys of one type for one host are refused, where OpenSSH accepts either.
- A failure of a strict opening that is not one of the cases above, such as no common key
  exchange method, gives the error of the table above, not a `HostKeyError`. Nothing is accepted
  that the file does not hold; only the message is less exact.
- For each opening Bogolang hands the SSH package a copy of the known keys of that host, in a
  private temporary folder, removed as soon as the opening ends. A hard kill of the program may
  leave it behind. It holds public keys only.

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

With that step off, the package no longer waits for the echo of a command on `asa`. A prompt left
over from before could then end a read with no answer at all. So on `asa` Bogolang waits itself:
a read ends only at the prompt that comes after the echo of its command, followed by a quiet of 1
second. Every read on `asa` lasts about 1 second longer; the limit stays 10 seconds. A `netmiko:`
platform reads as the package does: Bogolang does not know the shape of its prompt.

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
device does not, and the error says so. Without strict host keys, an unknown key is accepted, for
the jump host as for the device ([Host keys](#host-keys)). With `--replay` it is not contacted. It was tried once for real: a Linux server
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
- The same login checks the version 3 traps of the device in `on trap`
  ([watch-listen.md](watch-listen.md#traps)): one login per device, so the trap user is the user
  that polls.
- A device with an IPv6 address is asked over IPv6. An address with a zone, such as
  `fe80::1%eth0`, is refused before anything is sent, also under `--replay`:
  `ValueError: snmp: the address fe80::1%eth0 of core-sw1 holds a zone. SNMP to a link-local
  address is not supported in this version. Give its global address.`

Tried on a real device: version 3 with SHA and AES, over IPv4. Version 2c and IPv6 were not tried.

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
snapshot(d: Device, vrfs: list[str] = []) -> Snapshot
compare(a: Snapshot, b: Snapshot) -> SnapshotDiff
load_snapshot(path: str) -> Snapshot
```

`snapshot(d)` opens one session and reads the routes, the neighbours, the interfaces and the
configuration. Take one before a piece of work and one after, then compare them. `compare` takes two
topologies too ([the topology as a text](logs-topology.md#the-topology-as-a-text)).

On `ios`, `iosxe` and `junos` a snapshot holds both families: the IPv4 and the IPv6 routes, and the
IPv4 and the IPv6 addresses of each interface. Its IPv6 side is one whole: it is all there, or
none of it is. On `nxos`, `asa` and `aireos` a snapshot holds the IPv4 side only, as before, and
nothing IPv6 is sent. The example [`dual_stack`](../examples/dual_stack) compares two snapshots of
an IOS-XE router reached at an IPv6 address, on answers of a lab router, and names the IPv6 route
the router lost.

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
- `s.families` says what the snapshot holds: `(4, 6)` both families, `(4,)` the IPv4 side only
  because the IPv6 side was not read (then `s.ipv6_unread` gives the reason), and `None` for a
  snapshot that never tried: one of `nxos`, `asa` or `aireos`, a file saved by Bogolang 0.3.0, or
  one built by a program without `families`.
- On `ios` and `iosxe` the IPv6 side is read after everything else: `show ipv6 route`, then
  `show ipv6 interface brief`, then `show ipv6 route vrf NAME` for each VRF, in the order given. On
  `junos` the global IPv6 routes and the IPv6 addresses come from the answers already read (no
  new command), then `show route active-path table NAME.inet6.0 | display xml` for each VRF.
- When one IPv6 part cannot be read (refused, not whole, no saved file under `--replay`), nothing
  more IPv6 is sent and the snapshot keeps its IPv4 side only. It is still returned, with one
  warning line: `warning: R1: snapshot(): the IPv6 part was not read: REASON. The snapshot holds
  the IPv4 part only.` A replay folder saved by 0.3.0 for `ios` or `iosxe` has no IPv6 file, so a
  snapshot there gives this line once. An interface in a state that `show ipv6 interface brief`
  was not yet seen to print is such a part: Bogolang reads `[up/up]`, `[up/down]`, `[down/down]`
  and `[administratively down/down]` only, so a device with an interface in another state (such as
  `[down/up]`) keeps no IPv6 side in its snapshot and prints the warning line. When closing the
  session then fails, that error is added to the reason; it is not raised.
- With IPv6 read, the interface rows get a last column `ipv6_address`: the IPv6 addresses of the
  interface, joined by one space, as the device wrote them, or empty. On `ios` and `iosxe` the
  two lists are joined by interface name; an interface in one list and not in the other is a
  reason not to read IPv6. On `ios`, `iosxe` and `junos` the neighbour rows get a last column
  `mgmt_addresses`: every address of the neighbour, joined by one space (IPv4 only when the IPv6
  side was not read). `mgmt_address` stays as it was.
- When both snapshots read IPv6, `compare` compares the IPv6 routes too, and a changed interface
  line names the IPv6 addresses: `~ Gi1: 192.0.2.1 up/up ipv6 FE80::1, now 192.0.2.1 up/up ipv6
  none`. The `+` and `-` lines do not change. When only one side read IPv6, the IPv6 routes of
  both sides are left out (also routes a program put in a snapshot), and a section `IPv6` says
  which side was not read and why (`not read before: ...` or
  `not read after: ...`); the diff is then true. `d.ipv6_not_read_before` and
  `d.ipv6_not_read_after` give the reasons, or `""`. When neither side read IPv6, the text is
  the IPv4 text, as before.
- A thing the platform does not have is an empty list: no routes on AireOS, no neighbours on
  an ASA. Neighbours come from CDP, and from LLDP on Junos. The routes are those of the global
  table, unless VRFs are named (below).
- Two snapshots of two different devices are refused.

A snapshot can also keep the table of each VRF it is given, on IOS, IOS-XE, NX-OS and Junos. Take
both pictures around a change with the VRFs the device has at that moment:

```bogo
rt: Device = Device(name="edge-rt1", ip=192.0.2.1, platform="iosxe")
before: Snapshot = snapshot(rt, vrfs=vrfs(rt))
# the change goes here
after: Snapshot = snapshot(rt, vrfs=vrfs(rt))
print(compare(before, after))
print(after.vrfs)
```

- The global routes are read first, then the table of each VRF in the order given (a name given
  twice is read once), then the neighbours, the interfaces and the configuration, in one session.
- `s.routes` stays the global table. `s.vrf_routes` holds the rows of each VRF read, by name, in
  the order read; `s.vrfs` is the list of those names. An empty table is an empty list.
  `routes(s, vrf="NAME")` gives the table of a VRF the snapshot read.
- All or nothing: a VRF whose table the device does not prove (as for `routes(d, vrf=...)`) is a
  `VrfError`, the snapshot stops there and nothing is returned. So `vrfs=before.vrfs` for the
  second picture fails when the change removed a VRF; `vrfs=vrfs(d)` does not, and `compare` then
  shows that VRF as read before only. The same holds for a routing table, global or of a VRF, that
  cannot be read whole: it is a `ValueError` that ends with `snapshot() returned nothing.`, and no
  snapshot is returned ([planning-routes-acl.md](planning-routes-acl.md#route-lookup)).
- The list of interfaces and the list of neighbours are read whole or not at all too. A line of
  the interface answer that Bogolang cannot read, an answer with no interface and no header, a
  CDP entry the reader loses, or an address line under a neighbour that Bogolang cannot read, is
  a `ValueError` that says what was wrong, and no snapshot is returned. A log
  message inside the interface answer is left out, with a warning. The error says that the whole
  answer is the `.text` of `s.show(...)` on a session from `ssh(d)`.
- On NX-OS an unnumbered interface, printed on two lines with the interface that lends its address
  in brackets under it, is a row with an empty `ip_address` and the lender in the column
  `unnumbered`. That column is then on every row of the list, empty on the others. A list with no
  unnumbered interface has no such column, so test for it first: `"unnumbered" in r.columns`. An
  `unnumbered` line in any other form is refused, with its line named.
- A snapshot stops at the first table it cannot read whole. It reads the global routes, the routes
  of each VRF asked, the neighbours, the interfaces, then the configuration. Nothing is sent after
  the table that failed, not even `show running-config`.
- The address of a CDP neighbour in a snapshot row (`mgmt_address`) is the first IPv4 address of
  its `Entry address(es)` (on NX-OS, of its `Mgmt address(es)`), also when an IPv6 address is
  listed before it. `neighbors(d)` gives every address of the neighbour in `Neighbor.addresses`
  ([Neighbours](logs-topology.md#neighbours)).
- `compare` compares the global table, then each VRF read by both snapshots. A VRF read by one
  snapshot only is listed in `vrfs_only_before` or `vrfs_only_after`, in a section `VRFs` of the
  text, and its routes are not compared. The diff is then true, so `if compare(a, b):` never
  passes over a table it did not compare.
- `vrfs` takes a list (or a tuple) of names; `vrfs="BLUE"` is a `TypeError`. A name must pass the
  rule of `routes(d, vrf=...)`. On NX-OS the names `default` (the global table, which every
  snapshot already holds) and `all` (every VRF in one answer) are refused. On Junos the name
  `master` (the global table) is refused.
- A snapshot with `families` set (it tried IPv6) is saved as a file of version 3, with
  `"families"` after `"platform"`, and `"ipv6_unread"` after it when the IPv6 side was not read.
  Bogolang 0.3.0 refuses a version 3 file with a clear sentence. Otherwise a snapshot that read a
  VRF is saved as version 2, which Bogolang 0.2.0 refuses, and one with no VRF as version 1, as
  before. Every older file still loads, with `families` `None`, and saves back to the same bytes.
- Keep a snapshot with `save` and `load_snapshot`. A `Snapshot` kept with Python's `pickle` by
  Bogolang 0.2.0 has no VRF tables when this version reads it back: `routes(s)` still works, but
  printing it, `==`, `save`, `compare` and anything about its VRFs fail with `AttributeError`. One
  kept by 0.3.0 reads back with `families` `None`.

The output of [`snapshot_compare`](../examples/snapshot_compare) under `--replay` lists each
route, neighbour, interface and configuration line that moved, by section, and `No difference.`
for a device where nothing moved.

## The run record

Every command the program sends to a device is one line of the run record (the terminal settings the
SSH package sends by itself are not, see above): SSH commands, NETCONF requests, SNMP calls, the
lines of a change block, and the reach commands of [reach.md](reach.md). A session command that the
read-only rules refused is a line too, marked as failed, and so are a command the device refused and
a session that could not open (above). Each line holds the device, the command, the start time in
local time and in UTC, how long it took, whether it worked, and the error. A last column, `said`,
holds what a device answered to a line of a change it took
([changes.md](changes.md#the-run-record-of-a-change)); the table on standard error shows it only
when a line has something in it. Bogolang itself writes no password of a login in it; for NETCONF,
read the limits under [Secrets](apis-platforms.md#secrets). A line that worked (`ok`) is a command
the device did not refuse: it does not say the answer was the one asked. A VRF table that the answer
does not prove keeps its line and still raises `VrfError`
([planning-routes-acl.md](planning-routes-acl.md#route-lookup)).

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
| NETCONF answers | `FOLDER/DEVICE/netconf/...`, see [apis-platforms.md](apis-platforms.md#replay-and-saved-files) |
| Reach commands | `FOLDER/reach/...`, see [reach.md](reach.md#saved-answers---replay-and---save-replay) |

One command has one file. A program that reads the same command several times, in a loop
with `every` or `wait until` for one, saves only the last answer, and a replay gives that last
answer each time. A replay cannot give a command answers that change from one read to the
next.

The files are plain text, so a test can use an output written by hand. Its line ends are
read as a live session gives them: for example `\r\r\n` or `\n\r` is one line end, never a blank
line. A missing file stops the command and names the file needed:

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
  and the `change` block on the commit model of Junos ([changes.md](changes.md#changes-on-junos)), over
  SSH or over [NETCONF](changes.md#changes-over-netconf).

The readers were built against the answers of a virtual Junos switch of one release
(26.2R1.7), and the `change` block was tried on such a switch. No physical Junos device was
used. `optics` was not tried: it needs a device with a transceiver.

## What works on which platform

The table is `bogolang/platforms.py`. A function used on a platform that does not have it
is refused with one sentence that lists the platforms that do. Three functions do not read that
table: `logs()` checks no platform, RESTCONF keeps its own list (`iosxe` and `nxos`), and so does
NETCONF (`iosxe` and `junos`).

| | `ios` | `iosxe` | `asa` | `nxos` | `aireos` | `junos` | `netmiko:NAME` |
|---|---|---|---|---|---|---|---|
| `ssh`, `show`, `run`, saved outputs | yes | yes | yes | yes | yes | yes | yes |
| `serial` | yes | yes | | | | | |
| `backup` | yes | yes | yes | yes | yes | yes | |
| `snapshot` | yes | yes | yes, no neighbours, no `vrfs` | yes, no `vrfs` named `default` or `all` | yes, no routes, no `vrfs` | yes, no `vrfs` named `master` | |
| `routes` | yes | yes | yes, no `vrf` | yes, no `vrf="all"` | | yes | |
| `vrfs` | yes | yes | | yes | | yes | |
| Neighbours by CDP | yes | yes | | yes | yes | | |
| Neighbours by LLDP | yes | yes | | yes | | yes | |
| `optics` | yes | yes | | | | yes | |
| Configuration object, `audit` | yes | yes | yes | yes | | yes | |
| `acl` test, with `.applied` and `.other_uses` | yes | yes | yes | yes, IPv4 and IPv6 lists in block form; not the MDS one-line form | | yes | |
| `change` block | yes | yes | yes | yes | | yes | |
| Device timer (`revert_after`) | yes, but [do not rely on it](changes.md#the-device-timer-revert_after) | yes | | | | yes | |
| `logs` (no check: `show logging`, on Junos `show log messages \| no-more`) | yes | yes | yes | yes | yes | yes | yes |
| `restconf` | | yes | | yes | | | |
| `netconf`, to read | | yes | | | | yes | |
| `change` block over `netconf` | | | | | | yes | |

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
`terminal pager 0`, and no long line came back cut (its own configuration held `terminal width 511`). The change cases, with the device timer on IOS-XE 17.3 and on one IOS 15.2 switch, where a timer that ran out left the configuration locked, and without it on the ASA: see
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
hardware, `optics`, and NETCONF on IOS-XE. NETCONF has met one virtual Junos switch, for reads and for the
`change` block, and no other device. See [not-proven.md](not-proven.md).
