# Reference

Every name a Bogolang program can use with no import. This page is made from the code by
`tools/make_reference.py`: do not edit it by hand. `bogo doc NAME` prints one entry in the terminal.

## acl

Access-list test (DESIGN.md 21.5): would this list let this traffic pass, and which line decides?

### Acl

```
class Acl(name: str, kind: str, lines: list[str])

An IPv4 or IPv6 access list, read from a configuration by acl(). On Junos it is a firewall
filter of family inet or inet6.

name: its name or number
kind: "standard", "extended" or "ipv6"; "asa-extended" or "asa-standard" on an ASA (read with
network masks, never wildcards); "nxos" or "nxos-ipv6" on NX-OS; "filter" or "filter6" on Junos
lines: the permit and deny lines in order, without sequence numbers (an IPv6 list keeps a
`sequence N` written at the head of an entry; an ASA list keeps its inactive lines; an NX-OS
list keeps its sequence numbers, in text order, never sorted, and a list-level `fragments`
line, and, when an entry has no number, the remarks); on Junos the names of the terms, in
order
applied, other_uses: where the configuration applies the list, and the other lines that name
it (a list read by acl() only)

  .applied
      Where the configuration applies the list to traffic, in the order of the text: an
      interface, a line of the device, every interface (global) or traffic to the device
      (control-plane). Only the forms the test knows exactly; every other line that names the
      list is in other_uses. Raises AclError for a list that acl() did not read from a
      configuration.
  .other_uses
      Every other line of the configuration that names the list, in the order of the text, with
      the lines of its block in front: "route-map RM permit 10 / match ip address WEB". On Junos
      the statement up to the list's name. Banner text, descriptions, remarks and comments are
      not read, and a name is found only as a whole word between spaces. On Junos a name is
      compared as written, quotes kept: input "F"; does not name the filter F. A list whose name
      is a number is named only where the number follows a word that takes a list number (see
      the page). The test does not say what such a line does with the list. Raises AclError for
      a list that acl() did not read from a configuration.
  .permits(src: IP, dst: IP, port: int = 0, protocol: str = 'ip', src_port: int = 0) -> Verdict
      Would this list let the traffic pass? port and src_port of 0 mean "not said".
      
      Raises AclError when the list cannot be read with certainty, or when the answer
      depends on a protocol or a port that was not given. A line that names an object group is
      judged through the group; a group that cannot be read stops the test when its line is read.
      An IPv6 list is asked with IPv6 addresses; a flow that reaches its end is refused when it may
      be ICMP neighbour discovery. An ASA extended list is asked with IPv4 addresses, as the list
      writes them (real, untranslated); an ASA standard list is not judged. An NX-OS list (kind
      "nxos" or "nxos-ipv6") is asked with addresses of its family; on an NX-OS IPv6 list only
      tcp and udp questions are answered.
```

### acl

```
acl(cfg: Config, name: str) -> Acl

The access list of that name or number in a configuration: IOS and IOS-XE lists, standard and
extended, with a name or a number, and the object groups they name, and IPv6 lists
(`ipv6 access-list NAME`). On an ASA configuration (platform "asa"), the list written
`access-list NAME extended ...` or `access-list NAME standard ...`, with the objects and object
groups it names. On an NX-OS configuration (platform "nxos"), the block `ip access-list NAME`
or `ipv6 access-list NAME`, with the object groups it names. On a Junos configuration,
the firewall filter of that name (family inet, or family inet6). Its applied and other_uses
say where the same configuration applies the list and which other lines name it.
```

### AclError

```
class AclError(...)

The test cannot answer without guessing.
```

### AclUse

```
class AclUse(place: str, name: str, direction: str, line: str)

One place where a configuration applies an access list to traffic. Read-only.

place: "interface", "line", "global" (ASA access-group ... global) or "control-plane" (ASA
access-group ... interface NAME control-plane: traffic to the device itself)
name: the interface as the configuration writes it (on an ASA the name the access-group line gives;
on Junos interface.unit, such as ge-0/0/0.0); the line (vty 0 4 on IOS, vty on NX-OS); "" for global
direction: "in" or "out"
line: the line of the configuration that applies the list: its text with the spaces at both ends
removed and the inner spaces as written (on Junos the statement, its words joined by single spaces)

  .place
  .name
  .direction
  .line
```

### Verdict

```
class Verdict(permitted: bool, line: str, number: int)

True when the traffic passes. .line is the line that decides, .number its place in the list.

  .permitted
  .line
  .number
```

## audit

Audit rules (DESIGN.md 21.2).

### audit

```
audit(devices: list[Device], configs: str = '', parallel: int = 10) -> AuditResult

Run every rule on every device it is for. With configs="folder", read FOLDER/<name>.cfg
and contact no device.
```

### AuditResult

```
class AuditResult(rows: list[AuditRow])

What audit() gives: one AuditRow per rule and device in .rows. bool(result) is True when
nothing failed. print() shows it as a table; table() and export() take it as it is.

  .failed
      The rows that did not pass, in order.
  .passed
      True when no row failed. Also True when no rule was run.
```

### AuditRow

```
class AuditRow(device: str, rule: str, passed: bool, detail: str)

The result of one rule on one device.

device: the device name
rule: the rule name
passed: True when the rule held
detail: the first test that was false, or the error; empty when passed

  .device
  .rule
  .passed
  .detail
```

## capture

Capture files (DESIGN.md 29.9): the packets of a .pcap or .pcapng file, headers only.

### each_packet

```
each_packet(path: str) -> Iterator[Packet]

The packets of a .pcap or .pcapng file one by one, read as they come.
```

### Packet

```
class Packet(time: Moment, length: Size)

One packet of a capture file. Values the packet does not carry are None or empty.

  .time
  .length
  .src_mac
  .dst_mac
  .vlan
  .src
  .dst
  .protocol
  .src_port
  .dst_port
  .flags
  .dscp
  .ttl
  .payload_size
```

### read_capture

```
read_capture(path: str, limit: int = 0) -> list[Packet]

The packets of a .pcap or .pcapng file: all of them, or the first `limit`.
```

## change

The run-time side of the `change` block (DESIGN.md 6.2).

### Change

```
class Change()

The result of a change block (DESIGN.md 90.44 B5). Bogolang fills it as the change goes; a
program reads it. state: new, dry, applied, done, rolled back, not rolled back, not made, not
confirmed, in doubt. timer: none, runs, confirmed, unsure. Read-only.

  .device
  .name
  .state
  .done
  .dry
  .rolled_back
  .revert_after
  .timer
  .stopped
  .apply_total
  .rollback_total
  .rollback_went
  .rollback_refused
  .rollback_not_sent
  .backup
  .started
  .lasted
  .why
  .refused
  .applied
      The text of each apply line the device took. A new list at each read.
  .lines
      Every row of the change, in the order it went. A new list at each read.
  .warnings
      The program's own lines the device took with a warning. A new list at each read.
```

### ChangeError

```
class ChangeError(message: str, device: str, rolled_back: bool, *, change: Change | None = None)

A change did not go through. rolled_back says whether the rollback lines were sent.

  .change
      The result of the change block that raised this error (DESIGN.md 90.44 B4).
```

### ChangeLine

```
class ChangeLine(section: str, text: str, state: str, kind: str, answer: str, said: str, why: str, own: bool, prompt: str, start: Moment, lasted: Duration)

One row of a change: a line sent, a read, a verify test, or the opening of the session.
Read-only. section: open, read, timer, apply, verify, confirm, rollback (on Junos also enter,
compare, check, commit, leave). state: taken, refused, not sent, failed; a verify test is true,
false or not read. own: Bogolang wrote the row, not the program.

  .section
  .text
  .state
  .kind
  .answer
  .said
  .why
  .own
  .prompt
  .start
  .lasted
```

## checks

Service checks (DESIGN.md 29.10 and 29.11): certificate, web, DNS, NTP and SIP.

### cert_check

```
cert_check(host: Host, port: int = 443, timeout: Duration = 5s) -> CertCheck

Read the certificate of a TLS service, even one this computer does not trust.
```

### CertCheck

```
class CertCheck(error: str, seconds: float, expires: Moment | None = None, subject: str = '', issuer: str = '', names: list[str] | None = None, trusted: bool = False, self_signed: bool = False)

The certificate of a TLS service. .ok: one was read and it has not expired.

  .ok
  .error
  .time
  .expires
  .days_left
  .subject
  .issuer
  .names
  .trusted
  .self_signed
```

### dns_check

```
dns_check(name: str, server: Host | None = None, kind: str = 'A', timeout: Duration = 2s) -> DnsCheck

Ask a DNS server for a name. For PTR, name may be an address.
```

### DnsCheck

```
class DnsCheck(error: str, seconds: float, answers: list[str] | None = None)

A DNS question. .answers holds the records as text.

  .ok
  .error
  .time
  .answers
```

### http_check

```
http_check(url: str, timeout: Duration = 10s, verify: bool = True) -> HttpCheck

Read a web address. .ok for a status below 400. Sends no token.
```

### HttpCheck

```
class HttpCheck(error: str, seconds: float, status: int = 0)

A web address. .ok: the status is below 400.

  .ok
  .error
  .time
  .status
```

### ntp_check

```
ntp_check(server: Host, timeout: Duration = 2s) -> NtpCheck

Ask an NTP server for the time. .offset is this computer's clock against it.
```

### NtpCheck

```
class NtpCheck(error: str, seconds: float, offset: float = 0.0, delay: float = 0.0, stratum: int = 0)

An NTP server. .offset is this computer's clock against the server.

  .ok
  .error
  .time
  .offset
  .delay
  .stratum
```

### sip_check

```
sip_check(host: Host, port: int = 5060, transport: str = 'udp', timeout: Duration = 2s) -> SipCheck

Send one SIP OPTIONS. Any SIP answer makes .ok true: the status says the rest.
```

### SipCheck

```
class SipCheck(error: str, seconds: float, status: int = 0, reason: str = '', server: str = '')

A SIP device asked with OPTIONS. .ok: it answered in SIP, whatever the status.

  .ok
  .error
  .time
  .status
  .reason
  .server
```

## confobj

Configuration as an object (DESIGN.md 21.1): blocks found by indentation.

### InterfaceConfig

```
class InterfaceConfig(node: _Node)

An 'interface' block, read once when it is made. A line it cannot read leaves its field empty.

name: the interface, as an Intf
description: the description text, or empty
shutdown: True when the block holds "shutdown"
address: the primary IPv4 address as an IfAddr, or None
mode: "access", "trunk", "routed" or empty
access_vlan: the access VLAN number, or None
trunk_vlans: the allowed VLANs of a trunk as a VlanSet, or None when not written
ipv6_addresses: each "ipv6 address A/L" line with nothing after it, as an IfAddr, in block order
ipv6_link_local: the address of the last "ipv6 address A link-local" line, or None
ipv6_other: every other "ipv6 address" line, as written, without those two words

  .find(start: str) -> list[str]
      Every line under the first one, at any depth, that starts with this text, without its indentation.
  .has(start: str) -> bool
      True when find() finds at least one line.
  .ipv6_link_local
      The address of the last "ipv6 address A link-local" line, or None.
  .line
      The first line of the block, without its indentation.
  .lines
      The lines under the first one, the block's own indentation removed.
  .section(start: str) -> list[Section]
      Every block inside this one, at any depth, whose first line starts with this text.
```

### load_config

```
load_config(path: str, platform: str = 'ios') -> Config

A saved configuration, such as a nightly backup. Reads no device.
```

### Section

```
class Section(node: _Node)

One block: its first line and the lines under it.

  .find(start: str) -> list[str]
      Every line under the first one, at any depth, that starts with this text, without its indentation.
  .has(start: str) -> bool
      True when find() finds at least one line.
  .line
      The first line of the block, without its indentation.
  .lines
      The lines under the first one, the block's own indentation removed.
  .section(start: str) -> list[Section]
      Every block inside this one, at any depth, whose first line starts with this text.
```

## device

Device commands: inventory, read-only SSH sessions, tables, backup, diff, the run record.

### backup

```
backup(d: Device) -> Config

Read the running configuration of d over a read-only SSH session. Nothing is written on the device.
With BOGO_REPLAY set, the saved output is read. Use .save(path) to keep it in a file.
```

### Config

```
class Config(device: Device, text: str, taken: str)

A device configuration, from backup() or load_config(). On Junos the searches see only the
statements in effect.

device: the device it belongs to
text: the configuration as it was read
taken: when it was read, in UTC, as ISO text (for a file: the time the file was last written)

  .find(start: str) -> list[str]
      Every line, at any depth, that starts with this text, without its indentation. On Junos: every
      statement in effect whose path holds these words side by side, as one line.
  .has(start: str) -> bool
      True when find() finds at least one line.
  .hostname
      The name in the hostname line (system host-name on Junos). Empty text when there is none.
  .inactive
      Junos only: the paths marked inactive, such as "interfaces ge-0/0/1". ValueError on another platform.
  .interfaces
      Every interface block, read into fields. On Junos one entry per interface, then one per unit.
      An interface whose name cannot be read is left out.
  .lines
      The text cut into lines, as it is.
  .save(path: str) -> None
      Write the text to a file in UTF-8. load_config() reads it back.
  .section(start: str) -> list[Section]
      Every block, at any depth, whose first line starts with this text: c.section("router ospf").
  .set_lines
      Junos only: the whole configuration as set lines, with a deactivate line after what it
      switches off. ValueError on another platform.
  .warnings
      What a reader of this configuration must know. Empty on most configurations.
```

### ConfigDiff

```
class ConfigDiff(added: list[str], removed: list[str])

What diff() found. bool(d) is True when there is a difference. print() shows - and + lines.

added: the lines only in b, each with its section lines in front (on Junos: set lines)
removed: the lines only in a, written the same way
```

### Device

```
class Device(*, name: str, ip: IP, platform: str = 'ios', role: str = '', site: str = '', extra: dict[str, str] | None = None)

One network device, usually read from inventory(). Two devices with the same name are equal.

name: its name, used in messages, the run record and the replay folders
ip: the address Bogolang connects to
platform: "ios" by default; see the platform table for the others (junos, asa, nxos, ...)
role, site: free text, for the engineer's own sorting
extra: every other column of the device list, as text
```

### diff

```
diff(a: Config, b: Config) -> ConfigDiff

Section by section. A section that only moved is not reported.
```

### HostKeyError

```
class HostKeyError(sentence: str, device: str, address: IP, case: str)

A session that checks host keys (ssh(..., strict=True)) was refused, before any login was sent.
Bogolang raises it; a program catches it and reads its fields.

device: the name of the host refused, the device or the jump host
address: its address
case: unknown, changed, other type, revoked, two keys or no key
```

### inventory

```
inventory(path: str) -> list[Device]

Read a device list from a .csv, .xlsx (first sheet), .yaml or .yml file (DESIGN.md 26.7).
name and ip are required; unknown columns go to .extra.
```

### Output

```
class Output(text: str, command: str, device: Device)

The answer of one command. str() gives the text; "word" in output looks for a text in it.

text: the whole output as the device sent it
command: the command as it was sent
device: the device that answered

  .lines
      The text cut into lines.
  .table() -> list[Row]
      The output read into rows with the ntc-templates layouts. ValueError when no layout is known
      for this command on this platform; .text and .lines still hold the output.
```

### Row

```
class Row(data: Mapping[str, object])

One line of a table. row.status and row["status"] give the same text.

  .columns
      The column names, in small letters, in their order.
```

### serial

```
serial(port_name: str, speed: int = 9600, platform: str = 'ios', login: str = 'default') -> Session

A read-only session over a console port (DESIGN.md 26.5), the same as an SSH one. The device is
named after the port. A console that asks for no login works: with no login stored for the
profile, the user and the password are empty. With BOGO_REPLAY set, nothing is opened.
```

### Session

```
class Session(device: Device, transport: _Transport)

A read-only session to one device, made by ssh() or serial(). Use it in a `with` block so it
is closed at the end. .device is the device it talks to.

  .close() -> None
      Close the session. A `with` block does it for you.
  .run(command: str) -> Output
      Send one read-only command and return its output. Each command goes in the run record.
      
      Accepted first words: show, ping, traceroute, dir, more (on Junos: show, ping, traceroute,
      file list, file show). Anything else, a line break or a pipe that writes a file raises
      PermissionError. On Junos a ping with no count gets count 5.
  .show(command: str) -> Output
      run() with "show " put in front when the command does not start with it: s.show("version").
```

### ssh

```
ssh(d: Device, via: Device | None = None, strict: bool = False) -> Session

A read-only session, through the jump host `via` when one is given.
strict=True: the host key of the device, and of the jump host, must be known in the user's
OpenSSH file .ssh/known_hosts of the home. Else HostKeyError, before any login is sent.
In a project with strict_host_keys = true in bogo.toml, every session is strict.
With BOGO_REPLAY set, saved outputs are read and nothing connects.
```

## flow

The run-time side of the statements Bogolang adds (DESIGN.md 6.1 and 6.5).

### Alert

```
class Alert(raised: bool, since: Moment, lasted: Duration)

What an alert block is told: whether it runs for the raise or for the clear.

  .raised
  .since
  .lasted
  .cleared
      True when the block runs because the condition is no longer true. The opposite of .raised.
```

### BogoTimeout

```
class BogoTimeout(...)

A `wait until` did not come true in time.
```

### BogoWindowError

```
class BogoWindowError(...)

An `only between` block was reached outside its hours.
```

### confirm

```
confirm(question: str) -> bool

Ask yes or no at the keyboard. No keyboard means no. BOGO_YES=1 (bogo run --yes) means yes.
```

### dry_run

```
dry_run() -> bool

True when this run sends nothing: bogo run --dry, bogo test, a packed program started with --dry.
A program asks it to say "would add" and not "added".
```

### Failure

```
class Failure(item: object, error: str, kind: str)

One item of a parallel loop whose run ended with an error.

  .item
  .error
  .kind
```

### last_failures

```
last_failures() -> list[Failure]

The items of the latest parallel loop that ended with an error.
```

## listen

Listening for syslog, SNMP traps, NetFlow, IPFIX and sFlow (DESIGN.md 29.5 to 29.8, 29.11 and 91.20).

### listen

```
listen(duration: Duration | None = None) -> list[ListenCount]

Wait here while the listeners work: for that long, or until Ctrl+C or stop_listening().
Then the listeners are closed, what already waits is handled, and the counts are given.
In a replay it returns when every saved event has been handled.
```

### ListenCount

```
class ListenCount(kind: str, port: int)

What one listener did. .received counts packets; the other counts say what became of them.
An event whose block raised an error, or that still waited when the listening stopped, is in
.received only.

  .kind
  .port
  .received
  .handled
  .not_from
  .not_matching
  .unreadable
  .too_many
```

### stop_listening

```
stop_listening() -> None

Close every listener. May be called from inside a block. Events that still wait are not handled.
```

## logs

Log events (DESIGN.md 21.6): Cisco messages from `show logging` or a syslog file, and Junos lines from `show log messages` (DESIGN.md 30.3).

### LogEvent

```
class LogEvent(time: Moment | None, device: str, facility: str, severity: int | None, mnemonic: str, message: str, raw: str)

One log message, from logs() or read_logs().

time: when it happened, as a Moment; None when the line carries no date (an uptime stamp)
device: the device name; from a file, the name a syslog server wrote, or empty
facility: LINK in %LINK-3-UPDOWN; on Junos the program that wrote the line, such as rpd
severity: 0 (emergency) to 7 (debug); None when the line does not say, never a guess
mnemonic: UPDOWN in %LINK-3-UPDOWN; empty when there is none
code: the code as written, such as LINK-3-UPDOWN, or UI_COMMIT on Junos. A syslog message of the
    RFC 5424 form with no such code has its message id in code and in mnemonic
message: the text after the code
raw: the whole line as read

  .time
  .device
  .facility
  .severity
  .mnemonic
  .code
  .message
  .raw
```

### logs

```
logs(d: Device, zone: str = 'local') -> list[LogEvent]

The log events of d, from `show logging` (on Junos `show log messages | no-more`), over a read-only session.
zone is the zone of stamps that name none. A line that is not an event is skipped.
With BOGO_REPLAY set, the saved output is read.
```

### read_logs

```
read_logs(path: str, zone: str = 'local') -> list[LogEvent]

Cisco lines and Junos lines, from a file saved from a device or a syslog server.
```

### SyslogEvent

```
class SyslogEvent(time: Moment | None, device: str, facility: str, severity: int, mnemonic: str, message: str, raw: str, source: IP, received: Moment)

A LogEvent that arrived in a syslog packet (DESIGN.md 29.6): its sender and its arrival time
are always known. It is what the block of `on syslog` is given. A LogEvent read from a file or
from `show logging` has neither value, so a table of such events keeps its eight columns.

  .time
  .device
  .facility
  .severity
  .mnemonic
  .code
  .message
  .raw
  .source
  .received
```

## mail

mail(): send an email through the server stored with `bogo login --mail` (DESIGN.md 24.6). mail_draft(): write a mail to a .eml file for the engineer to open, read and send himself (91.24).

### mail

```
mail(to: str, subject: str, body: str, attach: list[str] | None = None) -> None

Send a mail. It leaves the computer and cannot be taken back: ask with confirm() first.
```

### mail_draft

```
mail_draft(to: str, subject: str, body: str, path: str, attach: list[str] | None = None) -> None

Write a mail to a .eml file and send nothing. Open the file in a mail program, read it, then
send it. A file already at path is replaced.
```

## marking

Marking names: DSCP values by name and back (DESIGN.md 24.3).

### dscp

```
dscp(name: str) -> int

The DSCP value of a name: dscp("EF") gives 46. Any case.
```

### dscp_name

```
dscp_name(value: int) -> str

The name of a DSCP value: dscp_name(46) gives "EF". A value with no name gives its number.
```

## meraki

Reading the Meraki Dashboard API (DESIGN.md 26.3). Built on web.request: replay, saving, run record.

### meraki

```
meraki(org: str = '', token: str = 'meraki') -> MerakiSession

A read-only Meraki Dashboard session. org is the name or the number of the organisation;
it may be left out when the key sees only one. token is the NAME of the stored API key.
```

### MerakiSession

```
class MerakiSession(org: str, token: str)

A read-only view of one Meraki organisation.

  .devices() -> list[Row]
      The devices of the organisation, one row each, all pages read.
  .get(path: str, **params: str) -> Reply
      Any other read of the Dashboard API: one request, no paging. path starts with /
  .networks() -> list[Row]
      The networks of the organisation, one row each, all pages read.
  .org_id
      The organisation's number. Looked up on first use; ValueError when org matches none or several.
  .org_name
      The organisation's name, looked up as for .org_id.
  .organizations() -> list[Row]
      Every organisation the API key sees, one row each, all pages read.
  .uplinks() -> list[Row]
      One row per uplink of each appliance, with the appliance's values beside it.
```

## net

Address types: IP, Net, IfAddr, MAC, Intf, VlanSet and summarize (DESIGN.md 4.4).

### free_nets

```
free_nets(block: Net, used: list[Net]) -> list[Net]

The free space of the block as the fewest subnets, in address order.
```

### IfAddr

```
class IfAddr(text: str)

An address with its prefix, as on an interface, such as 192.0.2.101/24.

  .ip
      The address alone: 192.0.2.10 for 192.0.2.10/24.
  .net
      The subnet it is in: 192.0.2.0/24 for 192.0.2.10/24.
  .prefix
      The prefix length: 24 for 192.0.2.10/24.
```

### Intf

```
class Intf(text: str)

An interface name. Gi1/0/24 and GigabitEthernet1/0/24 are the same interface.

  .exact(text: str) -> Intf
      A name kept exactly as written, with no IOS reading of its kind (DESIGN.md 30.3).
      For Junos names: ge-0/0/0, et-0/0/48:1, ae0, lo0, irb.100, ge-0/0/0.100.
  .kind
      The long kind, such as GigabitEthernet. A kind Bogolang does not know is kept as written.
  .long
      The long name, such as GigabitEthernet1/0/24.
  .numbers
      The numbers of the name: (1, 0, 24) for Gi1/0/24.
  .short
      The short name, such as Gi1/0/24. str() gives the same.
```

### IP

```
class IP(text: str)

One IPv4 or IPv6 address, such as 192.0.2.101 or 2001:db8::1.

  .is_private
      True for an address of a private range, as Python's ipaddress says: RFC 1918, loopback,
      link-local, documentation, fc00::/7 and others. 100.64.0.0/10 (carrier NAT) is not private.
  .to_python() -> _Addr
      The same address as a Python ipaddress object, for a package that wants one.
  .version
      4 or 6.
```

### MAC

```
class MAC(text: str)

A MAC address: 00:1a:2b:3c:4d:5e, 00-1A-2B-3C-4D-5E or 001a.2b3c.4d5e.

  .cisco
      The address in the Cisco form, 001a.2b3c.4d5e. str() gives 00:1a:2b:3c:4d:5e.
  .oui
      The maker's part, the first three bytes, as 00:1a:2b. vendor() gives the maker's name.
```

### Net

```
class Net(text: str)

A subnet such as 192.0.2.0/24 or 2001:db8::/32. The host part must be zero.

  .address
      The network address, the first of the subnet.
  .broadcast
      The last address of the subnet.
  .hosts
      The usable addresses one by one, without the network and broadcast addresses (on IPv6, without
      the first address). A /31 or /32 (/127 or /128) gives all its addresses. Made as they are read.
  .mask
      The subnet mask, such as 255.255.255.0.
  .overlaps(other: Net) -> bool
      True when the two subnets share at least one address. An IPv4 and an IPv6 subnet never overlap.
  .prefix
      The prefix length: 24 for 192.0.2.0/24.
  .size
      How many addresses the subnet holds, network and broadcast included: 256 for a /24.
  .split(prefix: int) -> list[Net]
      The subnets of that longer prefix, in order: Net("192.0.2.0/24").split(26) gives four /26.
      ValueError for a prefix not longer than this one, or for more than 65536 pieces.
  .to_python() -> _Network
      The same subnet as a Python ipaddress object, for a package that wants one.
  .version
      4 or 6.
  .wildcard
      The wildcard mask of access lists and OSPF, such as 0.0.0.255.
```

### net_of

```
net_of(address: IP, mask: IP) -> Net

The network that holds the address, from a subnet mask (255.255.255.0) or a wildcard (0.0.0.255).
```

### next_free

```
next_free(block: Net, prefix: int, used: list[Net]) -> Net

The first subnet of that prefix length in the block that overlaps no used subnet.
```

### summarize

```
summarize(nets: list[Net]) -> list[Net]

The shortest list of subnets that covers the same addresses.
```

### VlanSet

```
class VlanSet(text: str)

A set of VLAN numbers written as a list, such as 10-20,30.
```

## netconf

Reading a device over NETCONF (DESIGN.md 91.21). A client of Bogolang's own on paramiko.

### netconf

```
netconf(d: Device, via: Device | None = None, port: int = 830, timeout: Duration = 1min) -> NetconfSession

A NETCONF session over SSH to a Junos or IOS-XE device, with its stored login, through the jump
host `via` when one is given. A script can only read through it. A `change` block on Junos can use it
to make a change. timeout is the time for each request, at most 24h.
In a project with strict_host_keys = true in bogo.toml, the host key must be known for the address
and the port. With BOGO_REPLAY set, saved answers are read and nothing connects.
```

### NetconfSession

```
class NetconfSession(device: Device, port: int, timeout: Duration, link: _Link | None, capabilities: list[str], folder: Path | None)

A NETCONF session to one device, made by netconf(). Use it in a `with` block so it is closed at the
end. A script can only read through it. A `change` block on Junos can use it to make a change.
.device is the device it talks to. One session is for one thread.

  .capabilities
      What the device says it can do, in its order. It can be read after close().
  .close() -> None
      Close the session. A `with` block does it for you.
  .get(path: str = '') -> XmlReply
      The configuration and the state at a path of the data model, for example
      "ietf-interfaces:interfaces-state". With no path, all of it: on a large device this can be very long.
  .get_config(path: str = '') -> XmlReply
      The running configuration at a path of the data model, for example
      "ietf-interfaces:interfaces/interface[name=ge-0/0/0]", or on Junos "configuration/system".
      With no path, all of it.
```

### XmlReply

```
class XmlReply(text: str, what: str, device: Device, data: ET.Element, steps: Sequence[_Step], modules: _Modules, secrets: list[Secret])

What a device answered over NETCONF. .text is the whole answer, as XML. .rows, .value and .values
read a part of it, by a path that starts at what was asked for, for example "interface/name". Every
value is a text. On Junos, a statement that is switched off is in .text only.

  .rows(path: str = '') -> list[Row]
      One row for each element at the path, [] when there is none. The columns are the values directly
      under it.
  .text
      The whole answer as the device sent it, without its message-id. A configuration can hold
      password hashes and keys.
  .value(path: str = '') -> str
      The one value at the path, as text. LookupError when nothing is there.
  .values(path: str = '') -> list[str]
      Every value at the path, as text, [] when there is none.
```

## netflow

NetFlow 5, NetFlow 9 (RFC 3954), IPFIX (RFC 7011) and sFlow 5: the flow records of one UDP packet (DESIGN.md 29.8; sFlow 91.20, P3-D1 to P3-D9).

### Flow

```
class Flow(exporter: IP, src: IP | None, dst: IP | None, src_port: int, dst_port: int, protocol: str, size: Size, packets: int, start: Moment | None, end: Moment | None, in_if: int, out_if: int, tos: int, next_hop: IP | None, received: Moment, sampling_rate: int = 0)

One flow record, or one sampled packet of sFlow. A value the exporter did not send is None, 0 or an
empty text. The size of the flow (the argument size) is read as .bytes, a Size. .sampling_rate is N when
the exporter took one packet in N, 0 when it did not say: Bogolang does not multiply.

  .exporter
  .src
  .dst
  .src_port
  .dst_port
  .protocol
  .bytes
  .packets
  .start
  .end
  .in_if
  .out_if
  .tos
  .next_hop
  .received
  .sampling_rate
```

## optics

Optical readings from `show interfaces transceiver detail` (DESIGN.md 24.2), and on Junos from `show interfaces diagnostics optics | display xml` (DESIGN.md 30.3).

### OpticReading

```
class OpticReading(port: Intf, tx: Power | None, rx: Power | None, temperature: float | None, rx_low: Power | None, rx_high: Power | None, tx_low: Power | None, tx_high: Power | None, status: str, lane: int | None = None)

The optical reading of one port, from optics(). A value the device does not give is None.

tx, rx: transmit and receive levels in dBm
temperature: the module temperature in degrees Celsius
rx_low, rx_high, tx_low, tx_high: the device's low and high alarm thresholds
status: from rx against its thresholds: "ok", "low", "high", "no light" (-40 dBm or less), or
"unknown" when rx or a threshold is missing
lane: the lane of a multi-lane optic (Junos), else None
```

### optics

```
optics(d: Device) -> list[OpticReading]

The optical readings of d, one per port with a transmit or receive reading, sorted by port.
```

## output

table() and export(): rows on the screen, in a .csv or in a .xlsx (DESIGN.md 5.4).

### export

```
export(rows: Sequence[object] | AuditResult, path: str, columns: list[str] | None = None) -> None

Write the rows to a .csv (UTF-8 with a byte order mark, for Excel) or a .xlsx, by the file ending.
```

### table

```
table(rows: Sequence[object] | AuditResult, columns: list[str] | None = None) -> None

Print the rows as a table: numbers on the right, text on the left. Long lines are not cut.
```

## radio

Radio estimates (DESIGN.md 24.4): the loss that rain adds on a hop.

### rain_availability

```
rain_availability(margin: Gain, distance: Distance, freq: Frequency, rain_rate: float, polarization: str = 'horizontal', *, latitude: float) -> Percent

Share of an average year the hop stays up against rain, given its
fade margin.

From ITU-R P.530-12: Ap = A0.01 * 0.12 p^-(0.546 + 0.043 log10 p) at
latitudes of 30 degrees or more (north or south), and
Ap = A0.01 * 0.07 p^-(0.855 + 0.139 log10 p) below 30 degrees, for p
from 0.001 to 1 percent. latitude is the latitude of the hop in degrees,
north or south. It must be given: the two forms differ, and no place
on Earth is a fair default for every engineer. The p where Ap equals the margin is found by
bisection and the result is 100 - p.

The method cannot promise more than 99.999 percent: a larger margin
gives 99.999. A margin below the fade at p = 1 gives 99.0, which means
99 percent or less.

This is an estimate. It counts rain only, not multipath fading,
obstruction or equipment failure.
```

### rain_fade

```
rain_fade(distance: Distance, freq: Frequency, rain_rate: float, polarization: str = 'horizontal') -> Gain

Loss that rain adds on a line-of-sight hop, exceeded for 0.01 percent
of an average year, as a positive Gain in dB.

rain_rate is R0.01 in mm/h: the rain rate passed for 0.01 percent of the
year at the site, from the ITU-R P.837 maps or local records.

Loss per km: gamma = k * R^alpha, k and alpha from ITU-R P.838-3.
Effective length, ITU-R P.530-12 section 2.4.1: r = 1 / (1 + d / d0),
d0 = 35 exp(-0.015 R0.01) km (R0.01 capped at 100 mm/h in d0), and
A0.01 = gamma * d * r. P.530-12 says the method holds at least up to
40 GHz and 60 km; Bogolang accepts 1 to 100 GHz and up to 60 km.

This is an estimate. It counts rain only, not multipath fading,
obstruction or equipment failure.
```

## reach

Reach and lookup commands: ping, tcping, trace, resolve, scan, vendor, now (DESIGN.md 5.1).

### Hop

```
class Hop(number: int, ip: IP | None, rtt: Duration | None, sent: int = 1, received: int | None = None, min: Duration | None = None, max: Duration | None = None, ips: list[IP] | None = None)

One step of a trace. ip and rtt are None for a hop that did not answer.

  .number
  .ip
  .rtt
  .sent
  .received
  .loss
  .min
  .avg
  .max
  .ips
```

### Moment

```
class Moment(t: datetime)

A date and time that knows its zone.

  .clock
      The time of day as text, such as 14:05, in the moment's own zone.
  .date
      The date as text, such as 2026-03-01, in the moment's own zone.
  .hour
      The hour, 0 to 23, in the moment's own zone.
  .in_zone(zone: str) -> Moment
      The same moment as the clock of another zone shows it. zone as in now().
  .minute
      The minute, 0 to 59.
  .to_python() -> datetime
      The same moment as a Python datetime with its zone.
  .utc
      The same moment in UTC.
```

### now

```
now(zone: str = 'local') -> Moment

The current time in a zone: "local", a short name such as "UTC", or a full name of the zone
database such as "America/Lima". The short names (UTC, GMT, WAT, CET, CAT, SAST, EAT) are fixed
offsets with no summer time: for a place with summer time, give its full name.
```

### ping

```
ping(host: Host, count: int = 5, timeout: Duration = 2s, size: Size = 56B, interval: Duration = 1s, ttl: int = 64, source: IP | None = None, dont_fragment: bool = False, dscp: int = 0) -> PingResult

Ping a host with Bogolang's own packets. A host that does not answer gives ok False.
size is the data in each packet; with dont_fragment a packet too large for the path is not split
and counts as lost, and .reason says why.
```

### ping_all

```
ping_all(hosts: Sequence[Host], count: int = 3, timeout: Duration = 2s, size: Size = 56B, interval: Duration = 200ms, ttl: int = 64, source: IP | None = None, dont_fragment: bool = False, dscp: int = 0) -> list[PingResult]

Ping many hosts at the same time, from one process. The results come in the order of hosts.
```

### PingResult

```
class PingResult(sent: int, received: int, loss: Percent, min: Duration | None, avg: Duration | None, max: Duration | None, host: IP | None = None, jitter: Duration | None = None, times: list[Duration] | None = None, reason: str = '')

What came back from a ping. bool(result) is True when at least one reply came back.

  .sent
  .received
  .loss
  .min
  .avg
  .max
  .host
  .jitter
  .times
  .reason
  .ok
      True when at least one reply came back.
```

### resolve

```
resolve(target: str | IP) -> list[IP] | str

A name gives its addresses (empty list when it does not exist). An IP gives its name (empty text when none).
```

### scan

```
scan(net: Net, allow_large: bool = False, port: int | None = None) -> list[IP]

The addresses of a subnet that answer, in order. With port, a TCP check instead of ping.
```

### tcping

```
tcping(host: Host, port: int, timeout: Duration = 2s) -> bool

True when a TCP connection to the port opens. Works where ICMP is blocked.
A host name is tried at each of its addresses in turn, each with the full timeout, up to the first that
opens; the run record says which addresses were tried and which one opened.
```

### trace

```
trace(host: Host, max_hops: int = 30, probes: int = 3, timeout: Duration = 2s, dscp: int = 0) -> list[Hop]

The path to a host, hop by hop, with Bogolang's own probes. It stops where the host answers.
The result is a list of Hop. It is a Trace: Trace.of(result).host says which address was traced
(the first address of a name).
```

### Trace

```
class Trace(hops: list[Hop], host: IP)

What trace() gives when it runs: the hops in order, as a list of Hop, and the address traced.

host: the address traced; for a host name, the first address the system gave for it
trace() is declared to give list[Hop], as in 0.3.0, so the check sees a list[Hop]. To read host,
write Trace.of(t).host, or test isinstance(t, Trace) first.
list(t) and a slice of t are plain lists of Hop, without host.

  .host
      The address traced.
  .of(hops: list[Hop]) -> Trace
      The same list as a Trace, to read its host. ValueError for a list that trace() did not give.
```

### vendor

```
vendor(mac: MAC) -> str

The maker of a MAC address, from the vendor list shipped with Bogolang. Empty text when unknown.
```

## report

Reports: a template with {name} holes filled into an .html, .docx or .pdf file, and charts (DESIGN.md 24.5).

### chart

```
chart(rows: Sequence[object], x: str, y: str, path: str, kind: str = 'line', title: str = '') -> Picture

Draw column y against column x as a .png and return it as a Picture for report().
```

### Picture

```
class Picture(path: str)

A picture file to put in a report.

  .path
```

### picture

```
picture(path: str) -> Picture

A picture file to put in a report() hole. FileNotFoundError when the file does not exist.
```

### report

```
report(template: str, path: str, **values: object) -> None

Fill the template's holes and write path. Its ending (.html, .docx or .pdf) chooses the kind.
```

## restconf

Reading a device over RESTCONF (DESIGN.md 26.4). Built on web.request: replay, saving, run record.

### restconf

```
restconf(d: Device, verify: bool = True) -> RestSession

A read-only RESTCONF session to a device, with its stored login. Nothing is sent yet.
```

### RestSession

```
class RestSession(d: Device, verify: bool)

A read-only RESTCONF view of one device.

  .get(path: str) -> Reply
      One GET of https://<device>/restconf/data/<path>, path as in the data model,
      for example "ietf-interfaces:interfaces".
```

## routes

Route lookup (DESIGN.md 21.4): the routing table of a device or a snapshot, and its longest match.

### Route

```
class Route(net: Net, protocol: str, next_hop: IP | None = None, interface: str = '', distance: int = 0, metric: int = 0)

One route of a routing table.

net: the destination subnet
protocol: the device's code, such as C, S, O or "O E2"
next_hop: the next-hop address; None for a connected route or one with no next hop
interface: the outgoing interface as the device wrote it, or empty
distance: the administrative distance; 1 for a static the device shows none for, else 0 when not shown
metric: the metric, 0 when not shown

  .net
  .protocol
  .next_hop
  .interface
  .distance
  .metric
```

### routes

```
routes(source: Device | Snapshot, vrf: str = '') -> RouteTable

The routing table of a device, read over a read-only session, or of a saved snapshot (no device
is contacted). vrf names a VRF; on Junos the table NAME.inet.0. The answer must prove the table
of that vrf, else VrfError. An ASA takes no vrf. A table read from a device is given whole or not at all:
a table that cannot be read whole is a ValueError that says why, most often naming the first line it cannot
read. On ios, iosxe and junos the table holds both families, the IPv6 routes after the IPv4 ones; when the
IPv6 part cannot be read whole, the IPv4 table is given with families (4,), its reason in ipv6_unread and one
warning line. On junos the IPv6 routes of routes(d) are the table inet6.0 of the same answer, and those of
a vrf the table NAME.inet6.0, asked once NAME.inet.0 proved the vrf; an answer with no table and no error
there is a vrf with no IPv6 table: no IPv6 row, families (4, 6). On nxos and asa the IPv4 routes only, with
families (4,) and the reason in ipv6_unread, so an IPv6 lookup is an error. From a snapshot, the families and
the reason of the snapshot; a snapshot with no families (one saved by an earlier version, one of nxos, asa or
aireos, or one built by a program) gives families (4,).
With BOGO_REPLAY set, the saved output is read.
```

### RouteTable

```
class RouteTable(routes: list[Route], *, families: tuple[int, ...] | None = None, ipv6_unread: str = '')

The routes of one table, from routes(). .routes is the list; len() and a for loop work on it.
The lookup says what the table says: it does not follow a recursive next hop.

families: the families read, (4, 6), (4,) or (6,); None for a table built without it, which
answers every lookup, as version 0.3.0 did
ipv6_unread: why the IPv6 routes are not in a table with families (4,), else ""
ipv4, ipv6: a table of the routes of one family, in order

A lookup of a family the table was not read for raises ValueError, never None.

  .ipv4
      The IPv4 routes, in order, as a table. ValueError on a table not read for IPv4.
  .ipv6
      The IPv6 routes, in order, as a table. ValueError on a table not read for IPv6.
  .lookup(ip: IP) -> Route | None
      The longest match for ip (the first one when there are several), or None when no route matches.
      ValueError when the table was not read for the family of ip.
  .lookup_all(ip: IP) -> list[Route]
      Every route of the longest match for ip, such as the equal-cost paths. Empty when none matches.
      ValueError when the table was not read for the family of ip.
```

### vrfs

```
vrfs(d: Device) -> list[str]

The names of the VRFs of a device that have an IPv4 or an IPv6 table.

In the order of the device's answer, as the device wrote them; never the global table, never a
name that starts with __ (the device's own). On ios and iosxe, the VRFs whose protocols hold
ipv4 or ipv6; on nxos, every VRF but default. On junos, the routing instances that have a table
NAME.inet.0 or NAME.inet6.0, never master. ValueError when the device refused the read or its answer
is not a list of VRFs; never an empty list for an answer that cannot be read.
With BOGO_REPLAY set, the saved output is read.
```

## runtime

What a running Bogolang program needs from Bogolang itself.

### Untyped

```
class Untyped(o: object)

An object from a package with no types (DESIGN.md 15.3). It may be called and read
from, and every result is Untyped again until a line gives it a type. The checker knows
nothing about what is inside: a wrong name is found when the program runs.
```

## secret

Secret: a text that must not leak (DESIGN.md 4.5). .reveal() is the only way out.

### Secret

```
class Secret(text: str)

A text that must not leak, such as a password. print(), str() and f-strings show <secret>.
It cannot be pickled or copied. .reveal() is the only way to the text.

  .reveal() -> str
      The text itself. Give it only to what needs it; never print it or write it to a file.
```

## snapshot

Snapshot: routes, neighbours, interfaces and configuration of one device, read in one session.

### compare

```
compare(a: Snapshot | Topology, b: Snapshot | Topology) -> SnapshotDiff | TopologyDiff

a is before, b is after: two snapshots of one device, or two topologies.

Two snapshots: uptimes, hold times and metrics are not compared. The IPv6 routes and the IPv6
addresses of the interfaces are compared only when both snapshots read them (families (4, 6)).
Two topologies, such as a plan and the live network: links and devices are compared, addresses are not.
```

### load_snapshot

```
load_snapshot(path: str) -> Snapshot

A snapshot saved with .save(path). Contacts no device. Reads the versions 1, 2 and 3: a file of version 1
or 2 gives families None. ValueError when the file is not a snapshot, is damaged, or was written by another
snapshot version.
```

### Snapshot

```
class Snapshot(device: str, platform: str, taken: Moment, routes: list[Row], neighbors: list[Row], interfaces: list[Row], config: Config, vrf_routes: dict[str, list[Row]] | None = None, *, families: tuple[int, ...] | None = None, ipv6_unread: str = '')

The state of one device at one time, from snapshot() or load_snapshot(). Give two to compare().

device, platform: the device name and its platform
taken: when the snapshot was taken, as a Moment
routes, neighbors, interfaces: the parsed tables, as rows (neighbours from CDP, LLDP on Junos);
routes is the global table
vrf_routes: the table of each vrf read with snapshot(d, vrfs=[...]), by name, in the order read
vrfs: the names of the vrfs read (read-only)
config: the running configuration, as a Config
families: (4, 6) when the IPv6 part was read whole, (4,) when it was not; None for a snapshot of a platform
with no IPv6 reader (nxos, asa, aireos), from a file of version 1 or 2, or built without it
ipv6_unread: why the IPv6 part is not there, with families (4,); else ""

  .save(path: str) -> None
      Write it to a JSON file that load_snapshot() reads back. ValueError, and nothing written, when a
      vrf name is not one the loader reads.
  .vrfs
      The names of the vrfs read, in the order read. [] when none was read.
```

### snapshot

```
snapshot(d: Device, vrfs: list[str] = []) -> Snapshot

The commands come from the platform table. A thing the platform has not (routes on AireOS,
neighbours on an ASA) is an empty list. The routes are those of the global table.
vrfs names vrfs whose tables are read too, on ios, iosxe, nxos and junos; snapshot(d, vrfs=vrfs(d)) reads
them all. All or nothing: a vrf whose table the device does not prove is a VrfError, a routing table,
a list of interfaces or a list of neighbours that cannot be read whole is a ValueError, and no
snapshot is returned.
On ios, iosxe and junos the IPv6 side is read after the rest, as one whole: the IPv6 routes, the column
ipv6_address of the interfaces, and the IPv6 addresses in the column mgmt_addresses of the neighbours
(IPv4 addresses only otherwise); when a part of it cannot be read,
the snapshot holds the IPv4 side only, with families (4,), the reason in ipv6_unread and one warning
line. On nxos, asa and aireos the IPv4 side only, with families None.
```

### SnapshotDiff

```
class SnapshotDiff(routes_added: list[Row], routes_removed: list[Row], neighbors_added: list[Row], neighbors_removed: list[Row], interfaces_added: list[Row], interfaces_removed: list[Row], interfaces_changed: list[tuple[Row, Row]], config: ConfigDiff, vrfs_only_before: list[str] | None = None, vrfs_only_after: list[str] | None = None, *, ipv6_not_read_before: str = '', ipv6_not_read_after: str = '')

What compare(before, after) found. bool(d) is True when anything differs, or when a vrf was read
by one snapshot only; print() shows + - ~ lines.

routes_added, routes_removed, neighbors_added, neighbors_removed, interfaces_added,
interfaces_removed: the rows only in after, or only in before
interfaces_changed: (before, after) pairs of an interface whose address, status or protocol changed
config: the ConfigDiff of the two configurations
vrfs_only_before, vrfs_only_after: the vrfs read by one snapshot only, whose routes are not compared
ipv6_not_read_before, ipv6_not_read_after: why a snapshot holds no IPv6 part, else ""; the IPv6 routes and
addresses are compared only when both snapshots read them, and print() shows an IPv6 section when exactly one
did
```

### VrfError

```
class VrfError(sentence: str, device: str, vrf: str)

The table of a vrf that cannot be given safely: the device's answer does not prove it is the
table of the vrf asked, or, on nxos, vrf="all" would mix every vrf in one table (DESIGN.md
90.48). A ValueError, so a program that caught a ValueError still does. A RuntimeError too, so a
program that caught the RuntimeError of 0.2.0 for a Junos routing instance that does not exist
still does.

device: the device name
vrf: the vrf name asked
```

## snmp

SNMP reads: snmp_get and snmp_walk, read-only.

### snmp_get

```
snmp_get(d: Device, oid: str, timeout: Duration = 2s) -> SnmpValue

One value. LookupError when the device has nothing at that OID.
```

### snmp_walk

```
snmp_walk(d: Device, oid: str, timeout: Duration = 2s) -> list[SnmpValue]

Every value under the OID, in the device's order. Empty when there is none.
```

### SnmpValue

```
class SnmpValue(oid: str, kind: str, text: str)

One SNMP value. str() gives its text.

oid: the OID in numbers, such as 1.3.6.1.2.1.1.5.0
kind: integer, counter, gauge, timeticks, ip, oid, text or bytes
text: the value as text; bytes are written in hex as 0a:1b:2c, timeticks in hundredths of a second

  .oid
  .kind
  .text
  .number
      The value as a whole number, for integer, counter, gauge and timeticks. ValueError for any other kind.
```

## sources

Inventory from a web API (DESIGN.md 26.7). The file sources (.csv, .xlsx, .yaml) are in device.inventory.

### inventory_api

```
inventory_api(url: str, token: str = '', fields: dict[str, str] | None = None, verify: bool = True) -> list[Device]

Read the device list from a web API that answers a JSON list of objects.

token is the NAME of a token stored with `bogo login --api NAME`. fields maps a Bogolang field
(name, ip, platform, site, role) to the API's name for it. Every other value goes to .extra.
A platform Bogolang does not know does not stop the list: that device gets the platform ios and
the API's word in .extra["api_platform"]. Check a device's platform before running commands on it.
```

## telecom

Telecom maths (DESIGN.md 5.3): radio, fibre, traffic, voice and ports.

### Budget

```
class Budget(rx: Power, margin: Gain)

Result of link_budget(): received level and margin over the sensitivity.

  .ok
      True when the link closes: the margin is 0 dB or more.
```

### codec_bandwidth

```
codec_bandwidth(codec: str, layer: str = 'ip') -> Rate

Bandwidth of one call in one direction: (payload + headers) * 8 * packets per second.

Headers: 40 bytes IP + UDP + RTP for "ip", plus 18 bytes Ethernet (14 + FCS 4)
for "ethernet". 20 ms packets, 30 ms for G.723.1 (Cisco "Voice Over IP: Per
Call Bandwidth Consumption"). G.711: 80 kbps IP, 87.2 kbps Ethernet.
```

### eirp

```
eirp(tx: Power, antenna: Gain, cable_loss: Gain) -> Power

EIRP = tx - cable loss + antenna gain (ITU-R definition, in dBm).
```

### erlang_b

```
erlang_b(traffic: Traffic, lines: int) -> Percent

Blocking probability of offered traffic A on N lines (Erlang B).

Stable recurrence (ITU-T E.520 / Teletraffic Engineering Handbook, ITU-D):
B(0) = 1, B(n) = A * B(n-1) / (n + A * B(n-1)). No factorials.
```

### erlang_c

```
erlang_c(traffic: Traffic, agents: int) -> Percent

Probability that a call waits (Erlang C), from Erlang B:
C = N * B / (N - A * (1 - B)) (Teletraffic Engineering Handbook, ITU-D).
When A >= N the queue never empties: 100 percent.
```

### fibre_loss

```
fibre_loss(distance: Distance, wavelength: Wavelength, connectors: int, splices: int, *, per_km: Gain | None = None, per_connector: Gain = 0.5dB, per_splice: Gain = 0.1dB) -> Gain

Planned loss of a fibre run: km * per_km + connectors * per_connector
+ splices * per_splice (the TIA-568 / IEC 61280-4 loss budget method).

Without per_km the attenuation comes from the wavelength (15 nm either
side): 850 nm 3.0 dB/km, 1300 nm 1.0 dB/km (multimode), 1310 nm 0.35,
1550 nm 0.22, 1625 nm 0.25 dB/km (single-mode). 1300 and 1310 overlap:
the nearest nominal wins, and 1305 nm counts as 1300 (multimode).
These are planning values. The real loss of a fibre is what a
measurement (light source and power meter, or OTDR) says.
```

### fresnel

```
fresnel(distance: Distance, freq: Frequency, zone: int = 1) -> Distance

Radius of Fresnel zone n at the middle of the hop.

r = sqrt(n * wavelength * d1 * d2 / d), which at the middle (d1 = d2 = d/2)
is sqrt(n * wavelength * d / 4) (ITU-R P.530, P.526).
```

### fspl

```
fspl(distance: Distance, freq: Frequency) -> Gain

Free-space path loss, as a positive loss in dB.

FSPL = 20 log10(d) + 20 log10(f) + 20 log10(4 pi / c), d in m, f in Hz
(ITU-R P.525: L = 32.45 + 20 log10(f MHz) + 20 log10(d km); the constant
comes from the speed of light, 32.448, and is not rounded here).
```

### link_budget

```
link_budget(tx: Power, gains: list[Gain], losses: list[Gain], sensitivity: Power) -> Budget

rx = tx + sum(gains) - sum(losses); margin = rx - sensitivity.

Losses are given as positive numbers. A gain may be negative.
```

### mos

```
mos(loss: Percent, delay: Duration, jitter: Duration, codec: str) -> float

Estimated call quality (MOS, 1.0 to 4.5). It is an estimate, not a measurement.

ITU-T G.107 E-model, simplified form (Cole and Rosenbluth, 2001):
d = one-way delay + 2 * jitter (jitter buffer) + codec delay, in ms;
Id = 0.024 d + 0.11 (d - 177.3) when d > 177.3;
Ie_eff = Ie + (95 - Ie) * Ppl / (Ppl + Bpl), Ie and Bpl from ITU-T G.113 Appendix I;
R = 93.2 - Id - Ie_eff; MOS = 1 + 0.035 R + 7e-6 R (R - 60)(100 - R) (G.107 Annex B).
G.711 uses Bpl 25.1 (with packet-loss concealment). G.722 is treated as G.711.
G.726 has no Bpl in G.113, so it uses G.711's value with concealment.
```

### port_of

```
port_of(name: str) -> int

Well-known port of a service name, in any case (IANA registry).
```

### service_of

```
service_of(port: int) -> str

Main service name of a well-known port (IANA registry).
```

## template

Templates: text files of device lines with {name} holes (DESIGN.md 21.3).

### Template

```
class Template(path: str, text: str)

Device lines with holes, read from a file by template(path).

  .fill(d: Device, **values: Insertable) -> str
      The lines for device d, every hole filled. A hole takes its value from values first, then from
      d (name, ip, site, role, platform), then from d.extra. ValueError when a hole has no value or an
      empty one; TypeError for a Secret, as device text never holds a secret.
  .holes
      The names of the holes, each once, in the order they first stand in the file.
```

### template

```
template(path: str) -> Template

Read a template file. Mistakes in its braces or holes are found here.
```

## topology

Neighbours from CDP and LLDP, and the topology they draw (DESIGN.md 21.7).

### Link

```
class Link(a: str, a_port: str, b: str, b_port: str)

One cable of a Topology: device a, its port a_port, device b, its port b_port.
```

### Neighbor

```
class Neighbor(device: str, local_port: Intf, name: str, port: str, platform: str, ip: IP | None, source: str, addresses: tuple[IP, ...] = ())

One neighbour seen by CDP or LLDP, from neighbors().

device: the device that sees it; local_port: its own port
name: the neighbour's name; port: the neighbour's port as it announces it
platform: the neighbour's model or software as announced, or empty
ip: its management address: the IPv4 address the answer gives for it, else the first IPv6 address of
    addresses that is not link-local, multicast, loopback or unspecified; None when there is none
source: "cdp", "lldp" or "cdp+lldp" (CDP values first, gaps filled from LLDP)
addresses: every management address the neighbour announces, both families, link-local ones included,
    in the order of the answer, each once
```

### neighbors

```
neighbors(d: Device) -> list[Neighbor]

The neighbours CDP and LLDP see on d, one entry per neighbour and local port, sorted by local port.
```

### Topology

```
class Topology(nodes: list[str], links: list[Link], failed: list[tuple[str, str]], addresses: dict[str, tuple[IP, ...]] | None = None)

The devices and cables CDP and LLDP see. Built by topology().

addresses: for each name of nodes, the addresses that are known, IPv4 and IPv6: the ip of the Device
    first, then what the neighbours announce for it, link-local ones included, each once

  .draw(path: str, title: str = '', ports: bool = True, addresses: bool = False, top: list[str] | None = None) -> Picture
      Draw the topology as a .png or an .svg, chosen by the file ending, and return it as a Picture for report().
      
      ports: write the port names; addresses: write the first IPv4 and the first IPv6 address in each box.
      top: the devices of the top row, such as ["core-sw1", "core-sw2"]. Without it the middle of the network
      stands on top. A dashed box is a device that was asked and failed.
  .neighbors_of(name: str) -> list[str]
      The names linked to this node, sorted. ValueError when name is not a node.
  .path(a: str, b: str) -> list[str]
      The names from a to b with the fewest hops, both ends included. [] when there is no way.
      
      Hops are counted in what CDP and LLDP see: cables, not routing. It is not the path a packet takes.
  .read(text: str) -> Topology
      Read a text that .tree() wrote, or that you wrote in the same form, such as a plan of the network.
      
      It takes the text, not a path: Topology.read(Path("plan.txt").read_text()). Lines that start with # are
      comments. A line that does not fit is an error with its number: nothing is guessed.
  .save(path: str) -> None
      Write .json, .csv or .dot, chosen by the file ending.
  .tree(root: str | None = None, ascii: bool = False) -> str
      The topology as a text tree, one line for one link, seen from one device. print() it, or keep it in a file.
      
      root: the device on the first line, as in .nodes. Without it, the device with the most links.
      ascii: write |- `- and -- in place of the box signs, and only ASCII signs.
      On a line the left port is on the device above, the right port on the device named. ? is a port not known.
      (*) after a name: the device is shown in full on another line. The parts of the network with no link to the
      root follow, each after an empty line. Topology.read() reads the text back. Addresses and .failed are not in it.
```

### topology

```
topology(devices: list[Device], parallel: int = 10) -> Topology

Read the neighbours of every device, `parallel` at a time. A device that fails goes to .failed.
```

### TopologyDiff

```
class TopologyDiff(links_added: list[Link], links_removed: list[Link], links_changed: list[tuple[Link, Link]], links_not_read: list[Link], nodes_added: list[str], nodes_removed: list[str], failed_before: list[tuple[str, str]], failed_after: list[tuple[str, str]])

What compare(before, after) found between two topologies. bool(d) is True when anything differs, or when a
device of either side could not be read; print() shows + - ~ ? lines.

links_added, links_removed: the links only in after, or only in before
links_changed: (before, after) pairs of a link that has another port at one end
links_not_read: the links of one side only that join a device in .failed: nobody can say more
nodes_added, nodes_removed: the devices only in after, or only in before
failed_before, failed_after: .failed of the two topologies
```

## traps

SNMP traps: the decoding of one packet (version 1, 2c or 3) into a Trap.

### Trap

```
class Trap(source: IP, device: str, oid: str, uptime: Duration | None, values: list[SnmpValue], received: Moment)

One SNMP trap or inform (version 1, 2c or 3), as the block of `on trap` is given it. The community
and the keys are never kept.

source: the address that sent it
device: the name of the device of the `from` list with that address, or empty
oid: which trap it is; a version 1 generic trap is given its version 2c OID
uptime: the sender's uptime as a Duration, or None when the trap does not carry it
values: the other values, as SnmpValue
received: when it arrived, as a Moment

  .source
  .device
  .oid
  .uptime
  .values
  .received
```

## units

Quantities with units (DESIGN.md 3.1, 4.3).

### ClockTime

```
class ClockTime(text: str)

A time of day, "HH:MM" from 00:00 to 23:59. str() gives 02:00.

  .hour
  .minute
```

### combine

```
combine(a: Power, b: Power) -> Power

Sum of two powers, added in milliwatts.
```

### Distance

```
class Distance(value: float, unit: str)

Length. Base unit m. Shown in m or km. Feet (ft) and miles (mi) can be written and asked for.

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Duration

```
class Duration(value: float, unit: str)

Time span. Base unit s. Shown in ms, s, min, h or d (90s shows as 1.5min).

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Frequency

```
class Frequency(value: float, unit: str)

Frequency. Base unit Hz. Shown in Hz, kHz, MHz or GHz.

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
  .wavelength
      The wavelength of this frequency in nm, from the speed of light in a vacuum.
```

### Gain

```
class Gain(value: float, unit: str)

A gain or loss. Base unit dB; dBi is the same number. Shown in dB.

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### PacketRate

```
class PacketRate(value: float, unit: str)

Packets per second. Base unit pps.

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Percent

```
class Percent(value: float, unit: str)

Percentage. Base unit pct. Values below 0 or above 100 are allowed.

  .value
  .fraction
      The value as a fraction: 25 percent gives 0.25.
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Power

```
class Power(value: float, unit: str)

A power level. Base unit dBm. dBW is dBm - 30. mW and W must be above
zero. Shown in dBm. Power + Power is refused: use combine(). -X, X * number
and X / anything are refused too: a level is a logarithm.

  .value
  .to(unit: str) -> float
      The level as a plain number in dBm, dBW, mW or W: Power(0, "dBm").to("mW") gives 1.0.
```

### Rate

```
class Rate(value: float, unit: str)

Bit rate. Base unit bps. Shown in bps, kbps, Mbps or Gbps.

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Size

```
class Size(value: float, unit: str)

Amount of data. Base unit B (bytes). kB, MB, GB are powers of 1000,
KiB, MiB, GiB powers of 1024. Shown in B, kB, MB or GB only.

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Traffic

```
class Traffic(value: float, unit: str)

Telephone traffic. Base unit erl (erlangs).

  .value
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

### Wavelength

```
class Wavelength(value: float, unit: str)

Wavelength of light. Base unit nm, shown in nm.

  .value
  .frequency
      The frequency of this wavelength, from the speed of light in a vacuum.
  .to(unit: str) -> float
      The value as a plain number in that unit: Rate(1.5, "Gbps").to("Mbps") gives 1500.0.
      ValueError for a unit this kind does not have.
```

## web

Reading a web API (DESIGN.md 26.1 and 26.2). Meraki, RESTCONF and the API inventory sit on this.

### http_get

```
http_get(url: str, token: str = '', params: dict[str, str] | None = None, verify: bool = True, timeout: Duration = 10s) -> Reply

Read a web address. token is the NAME of a token stored with `bogo login --api NAME`.
```

### Reply

```
class Reply(status: int, text: str, url: str, headers: dict[str, str] | None = None)

What a server answered. .rows() and .value() read it as JSON.

  .status
  .text
  .url
  .headers
  .data() -> object
      The answer read as JSON: a dict, a list or a plain value. ValueError when it is not JSON.
  .rows(key: str = '') -> list[Row]
      The answer as rows, when it is a JSON list of objects. key names the list when it sits
      inside an object, as in .rows("items").
  .value(path: str) -> str
      One value of the JSON answer, as text. The path is written a.b.0.c
```

### webhook

```
webhook(name: str, text: str) -> None

Post one text to the webhook stored with `bogo login --webhook NAME`. It leaves the computer
and cannot be taken back. With `bogo run --dry` or `--replay` it is shown and not sent.
```
