# APIs and other platforms

This page covers the ways Bogolang reads other than a command line over SSH: web APIs, Meraki,
RESTCONF, NETCONF, the serial console and an inventory from an API. It also covers the one thing
Bogolang posts (`webhook`), the five service checks and the reading of capture files.

Everything here only reads, but for `webhook`. A change to a device stays in a `change` block,
over SSH or the console, and on Junos also over NETCONF (see [changes](changes.md)). Every call works on saved answers with
`bogo run --replay FOLDER` and is a line of the run record (see [the tools](tools.md)).

## Stored tokens

A token or an API key is never written in a program. It is stored once, under a name, in the
protected store of the operating system:

```
bogo login --api nms
bogo logout --api nms
```

A program gives the name, `token="nms"`, never the value. A name is made of letters, digits,
dot, dash and underscore. A program that names a token that is not stored stops with:
`No token is stored under the name 'nms'. Store it first with: bogo login --api nms`. In a
replay no token is read.

## `http_get`

| Command | Gives |
|---|---|
| `http_get(url: str, token: str = '', params: dict[str, str] \| None = None, verify: bool = True, timeout: Duration = 10s)` | `Reply` |

- Only reading exists: every request is a GET. There is no `http_post`.
- The token is sent as `Authorization: Bearer`.
- **A token never goes to another host.** A redirect is followed only to the same host, port
  and scheme. Any other is refused, and the other host is never contacted.
- A token is masked as `***` in errors and in saved replay files, even when the server repeats
  it in its answer.
- `params` are added to the address as a query.
- `verify=False` accepts a certificate the computer does not trust, for a server that signed
  its own. Bogolang then says so on standard error, once per host.
- An answer of 400 or more stops the program with the status and a hint (401: the token is
  missing or not accepted; 403: not allowed; 404: nothing there; 429: too many requests).

### `Reply`

| Member | Gives |
|---|---|
| `.status` | `int` |
| `.text` | `str`, the answer as it came |
| `.url` | `str` |
| `.headers` | `dict[str, str]`, names in small letters |
| `.data()` | `object`, the answer read as JSON |
| `.rows(key: str = '')` | `list[Row]`, when the answer is a JSON list of objects; `key` names the list when it sits inside an object |
| `.value(path: str)` | `str`, one value of the JSON, the path written `a.b.0.c` |

A value inside a row is text. A whole number written `20.0` reads as `20`. A list or an object
inside a row is kept as its JSON text. A name of a data model that holds a dot cannot be reached
with `.rows()` or `.value()`; colons and dashes work.

```bogo
r: Reply = http_get("https://nms.example.com/api/v1/devices", token="nms")
print(r)
print(r.status, r.value("count"), r.value("items.0.hostname"))
table(r.rows("items"), ["hostname", "ip", "device_type"])
```

Run with `--replay` on a saved answer:

```
Reply(200, 350 characters, https://nms.example.com/api/v1/devices)
200 3 core-sw1
hostname  ip            device_type
--------  ------------  -----------
core-sw1  192.0.2.1     cisco_xe
edge-fw1  192.0.2.3     cisco_asa
dist-sw9  198.51.100.9  acme_os
```

In a replay each answer is read from `FOLDER/web/NAME.json`. A run with
`--save-replay FOLDER` writes those files. A missing file stops the program and names the file
it needs.

- `NAME` is the host and the path of the address, in small letters, with each run of other
  signs written `_`, cut at 80 signs, then `_` and the first 8 hex digits of the SHA-1 of the
  whole address (with its query). `https://nms.example.com/api/v1/devices` gives
  `nms_example_com_api_v1_devices_bf748070.json`. The mark keeps two addresses that differ only
  in their query in two files. The simplest way to write one by hand is to run once and read the
  name in the error.
- The file is JSON: `{"status": 200, "text": "...", "headers": {...}}`. `status` and `text` are
  required; `text` is the answer as one text, so a JSON answer is written inside it as a quoted
  text. `headers` is optional: a saved run keeps only `link`, `retry-after` and `content-type`.

## `webhook`

| Command | Does |
|---|---|
| `webhook(name: str, text: str)` | posts one text to the webhook stored under that name |

```
bogo login --webhook noc
bogo logout --webhook noc
```

- The address of a webhook is a secret: whoever has it can post. So it is stored once, and a
  program holds only its name. The address is never shown, in an error, the run record or the
  output.
- The address must start with `https://`.
- The text is posted as JSON, `{"text": "..."}`. Slack, Mattermost, Google Chat and Teams
  workflows read this form.
- No redirect is followed. An answer of 300 or more is an error. The time limit is 10 seconds.
- A post leaves the computer and cannot be taken back.
- **With `bogo run --dry` the text is shown and not sent:**

```
DRY RUN: webhook noc would post this text. Nothing is sent.
dist-sw9 has a platform Bogolang does not know
```

Under `--replay` nothing is posted either. The line
`REPLAY: webhook NAME. Nothing is sent.` is printed, then the text, and no line goes to the
run record. Each real post is a line of the run record: the name, and whether it left. **No webhook has been posted to a real service.** See
[watching and listening](watch-listen.md) for `webhook` inside `alert when`.

## Meraki

| Command | Gives |
|---|---|
| `meraki(org: str = '', token: str = 'meraki')` | `MerakiSession` |

- `org` is the name or the number of the organisation. It may be left out when the key sees
  only one. A name that matches none, or more than one, is an error that lists the
  organisations the key sees.
- `token` is the name of the stored API key: `bogo login --api meraki`.

| Member | Gives |
|---|---|
| `.organizations()` | `list[Row]` |
| `.networks()` | `list[Row]`, of the organisation |
| `.devices()` | `list[Row]`, of the organisation |
| `.uplinks()` | `list[Row]`, one row per uplink of each appliance, with the appliance's values beside it |
| `.get(path: str, **params: str)` | `Reply`, any other read of the Dashboard API: one request, no paging; `path` starts with `/` |
| `.org_id`, `.org_name` | `str` |

- Long lists are fetched page by page without the program asking. The next page is followed
  only on Meraki's own API host.
- When Meraki answers "too many requests", Bogolang waits the time Meraki gives, at most 60
  seconds, and asks again, up to 5 times.
- Only reading exists. The run record names the device `meraki`.
- A column name with capitals can be read with a dot: `row.publicIp`, `d.networkId`.

The example [meraki_inventory](../examples/meraki_inventory) lists the devices of one
organisation and those not on a wanted firmware:

```bogo skip
m = meraki(org=MerakiInventory.org)
networks = {n.id: n.name for n in m.networks()}
devices = m.devices()
print(f"{m.org_name} ({m.org_id}): {len(networks)} networks, {len(devices)} devices")
table(devices, ["name", "model", "serial", "lanIp", "firmware"])
```

On its saved answers:

```
Example Org (500100): 2 networks, 6 devices

name       model       serial          lanIp          firmware
---------  ----------  --------------  -------------  ------------
hq-mx1     MX85        Q2EX-AMPL-0001  192.0.2.1      MX 18.211.2
hq-ms1     MS225-48LP  Q2EX-AMPL-0002  192.0.2.2      MS 17.1.4
hq-mr1     MR46        Q2EX-AMPL-0003  192.0.2.11     MR 31.1.6
hq-mr2     MR46        Q2EX-AMPL-0004  192.0.2.12     MR 30.7
north-mx1  MX68        Q2EX-AMPL-0005  198.51.100.1   MX 18.107.10
north-mr1  MR36        Q2EX-AMPL-0006  198.51.100.11  MR 31.1.6
```

## RESTCONF

| Command | Gives |
|---|---|
| `restconf(d: Device, verify: bool = True)` | `RestSession`; nothing is sent yet |
| `RestSession.get(path: str)` | `Reply`: one GET of `https://DEVICE/restconf/data/PATH` |

- It works on the platforms `iosxe` and `nxos`. `ios`, which an inventory line gets when it
  names no platform, is refused: an IOS-XE device needs `platform=iosxe`.
- It uses the stored device login (`bogo login`), over HTTPS, read at the first request.
- `path` is written as in the device's data model, for example `"ietf-interfaces:interfaces"`.
  It is sent as written. Query options are not in this version.
- An error says what to do: a certificate the computer does not trust (use `verify=False` for a
  device that signed its own), RESTCONF turned off (on IOS-XE `restconf` and
  `ip http secure-server`, on NX-OS `feature restconf`), a refused login.

```bogo
r1: Device = Device(name="edge-rt1", ip=192.0.2.254, platform="iosxe")
s: RestSession = restconf(r1)
ifaces: Reply = s.get("ietf-interfaces:interfaces")
print(ifaces.status)
```

**RESTCONF has never read a real device.** See [not proven](not-proven.md).

## NETCONF

NETCONF gives the configuration and the state of a device as XML, over SSH. Bogolang reads the
XML and gives rows and texts. New in 0.4.0.

| Command | Gives |
|---|---|
| `netconf(d: Device, via: Device \| None = None, port: int = 830, timeout: Duration = 1min)` | `NetconfSession`, open |

| Member of a `NetconfSession` | Gives |
|---|---|
| `.get_config(path: str = '')` | `XmlReply`: the running configuration at a path |
| `.get(path: str = '')` | `XmlReply`: the configuration and the state at a path |
| `.capabilities` | `list[str]`: what the device says it can do. It can be read after `close()` |
| `.device` | `Device` |
| `.close()` | closes the session. A `with` block does it for you |

- **It only reads.** The only requests these commands send are `get`, `get-config` and `close-session`.
  To change a device, give the session to a `change` block. That works on Junos only: see
  [Changes over NETCONF](changes.md#changes-over-netconf).
- It works on the platforms `junos` and `iosxe`. `ios`, which an inventory line gets when it names
  no platform, is refused: an IOS-XE device needs `platform=iosxe`. NX-OS and ASA are not in this
  version.
- NETCONF must be on in the device: `set system services netconf ssh` on Junos, `netconf-yang` on
  IOS-XE. The Junos line was tried on one virtual switch. The IOS-XE line was not tried.
- With no path, `get_config()` and `get()` ask for everything. On a large device that can be long.
  On the one Junos switch that was tried, `get()` gave the configuration and one empty element, and no
  state of the interfaces.
- One session is for one thread. In a `for ... parallel` loop, open one session in each turn.

```bogo
r1: Device = Device(name="edge-rt1", ip=192.0.2.254, platform="iosxe")
with netconf(r1) as nc:
    cfg: XmlReply = nc.get_config("ietf-interfaces:interfaces")
    table(cfg.rows("interface"), ["name", "description", "enabled"])
    for a in cfg.rows("interface/ipv4/address") + cfg.rows("interface/ipv6/address"):
        print(IP(a["ip"]))
    port: XmlReply = nc.get("ietf-interfaces:interfaces-state/interface[name=GigabitEthernet1]")
    print(port.value("oper-status"), int(port.value("statistics/in-errors")))
```

Run with `--replay` on saved answers written by hand for this page:

```
name              description      enabled
----------------  ---------------  -------
GigabitEthernet1  To the provider  true
GigabitEthernet2  Spare            false
192.0.2.254
2001:db8::254
up 12
```

The same on Junos, in the model of Junos itself, for a device at an IPv6 address behind a jump
host:

```bogo
jump: Device = Device(name="jump1", ip=198.51.100.5, extra={"login": "jump"})
sw6: Device = Device(name="core-sw6", ip=ip"2001:db8::16", platform="junos")
with netconf(sw6, via=jump, timeout=2min) as nj:
    part: XmlReply = nj.get_config("configuration/interfaces")
    print(part.values("interface/name"))
    print(part.value("interface[name=ge-0/0/1]/description"))
    print(part.values("interface/unit/family/inet6/address/name"))
```

Again on saved answers written by hand:

```
['ge-0/0/0', 'ge-0/0/1']
To edge-rt1
['2001:db8:0:1::16/64', '2001:db8:0:2::16/64']
```

### The path of a request

A path is written as in the data model of the device. Bogolang makes the XML from it. A program
writes no XML and no XPath.

| Path | Asks for |
|---|---|
| `""` | everything |
| `ietf-interfaces:interfaces` | the node `interfaces` of the module `ietf-interfaces`, and all under it |
| `ietf-interfaces:interfaces/interface[name=ge-0/0/0]` | one entry of a list |
| `ietf-interfaces:interfaces/interface[name=ge-0/0/0]/enabled` | one value of it. The device sends the key with it |
| `ietf-interfaces:interfaces/interface/ietf-ip:ipv4` | a node that another module adds |
| `configuration/system/services` | on Junos, a part of the configuration in its own model |

- The first name carries its module. A name with no module has the module of the name before it.
  The one exception is `configuration` on Junos: no name of such a path takes a module.
- A leading `/` changes nothing.
- Names are written with the same capitals and small letters as in the model.
- A list with several keys takes several brackets:
  `route[prefix=2001:db8::/32][next-hop=2001:db8::1]`. A `/` inside a bracket is part of the value. A
  value that holds a `]` is written in quotes: `[name="a]b"]`. A value in quotes is sent with the
  spaces it holds. In an answer, spaces at the ends of a key do not count.
- The module must be one that the device names. Bogolang looks in the hello, the first message of
  the device. When the module is not there and the device offers its YANG library (its own list of
  modules), Bogolang reads that library, once in a session. The hello wins over the library. A
  module that neither names is an error that gives the near names. Bogolang never guesses.
- The one Junos switch that was tried did not name `ietf-interfaces` in its hello and offered no
  library. There a path such as `ietf-interfaces:interfaces` is a `LookupError`, and nothing is sent.
  Paths that start with `configuration` work.
- On that switch, a part of the configuration that is not set, such as `configuration/snmp`, gave an
  empty answer and no error. A name that Junos does not have was refused by the switch, and the session
  went on.

### `XmlReply`

| Member | Gives |
|---|---|
| `.text` | `str`: the whole answer, as XML, without its message number |
| `.rows(path: str = '')` | `list[Row]`: one row for each entry at the path |
| `.value(path: str = '')` | `str`: the one value at the path |
| `.values(path: str = '')` | `list[str]`: every value at the path |

- The path of these three starts at what was asked for. After
  `get_config("ietf-interfaces:interfaces")`, the names are at `interface/name`.
- Here a module is not needed: `ipv4` finds that name in any module. `ietf-ip:ipv4` finds it in that
  module only. When a step names its module, its key must be of that module too.
- **Every value is a text.** Write `int(...)` or `IP(...)` where you need more. A value with a
  prefix, such as `ianaift:ethernetCsmacd`, is given as the device wrote it.
- White space at the ends of a value is taken off: space, tab, carriage return and line feed. Any
  other sign, such as a no-break space, is kept.
- A row holds the values directly under the entry. A name with a dash is read `r["oper-status"]`. A
  place with more names under it gives no column: go on to it, as `rows("interface/ipv4/address")`
  does. A name that comes several times gives one column, its values with a space between them. Two
  different names of one entry that give the same column, such as `MTU` and `mtu`, are an error.
- **A wrong name can look like an empty list.** `.rows` and `.values` give `[]` when nothing is at the
  path, and XML does not say whether the name could have been there. `.value` is a `LookupError`
  instead, with the names that are there.
- A key is compared as text. When the entries are there and none has the key as the path writes it,
  that is an error, not an empty answer: a device can write `2001:DB8::1` for `2001:db8::1`.
- On Junos, a statement that is switched off is in `.text` only, marked `inactive="inactive"`. What a
  statement takes from `groups` is not written under it: the whole configuration holds the group and
  the line `apply-groups`. Both were seen on one switch, on one release.
- A word with no value, such as `disable` under an interface of Junos, gives a column with an empty
  text.
- **Use `.rows` for many entries.** Each call of `.value` goes through the whole list, so one call for
  each entry is slow on a long list. Measured on one Windows PC, for 2 000 interfaces: 6.6 s with
  `.value` on `iosxe` and 9.0 s on `junos`, against at most 0.05 s for one call of `.rows`. For
  1 000 interfaces: 1.8 s and 2.9 s.
- An `XmlReply` cannot be pickled or deep-copied, so it cannot go to another process. Pass its
  `.text`, or the rows.

### Port, login, host keys and jump host

- The port is 830. Give another with `port=`. Port 22 is never tried by itself.
- The login is the stored one of the device (`bogo login`), as for `ssh`: a user and a password. SSH
  keys and agents are not used.
- Any host key is accepted, as `ssh` does by default. In a project with
  `strict_host_keys = true` the key must be known, for this port: see
  [Host keys](devices.md#host-keys). `netconf` has no `strict` argument.
- `via=` is a jump host, as for `ssh` ([The jump host](devices.md#the-jump-host)). Bogolang reaches the
  jump host on port 22, and the jump host must be able to reach the port of the device.
- A link-local address with its zone, such as `fe80::1%eth0`, is refused.

### Time, size and Ctrl+C

- `timeout` is the time for each request, up to the last byte of its answer: 1 minute if you do not
  give it, 24 hours at most. The time Bogolang then takes to read the XML is not counted.
- The opening has its own limits, which `timeout` does not change: 15 seconds for the connection,
  then 60 seconds for all the rest. A close waits at most 5 seconds.
- **An answer larger than 64 MiB is refused.** Ask for a smaller part. Measured, an answer of 64 MiB
  took from about 220 MiB of memory (one long text) to more than 1.6 GiB (very many tiny elements)
  while it was read. That is for each session that reads at the same moment. On Linux the system can
  end the program before Bogolang can say that memory is short.
- An `XmlReply` keeps the answer in memory as long as the program holds it. Measured on one Windows
  PC, for an answer of 64 MiB: 438 MiB when it is made of small elements, 128 MiB when it is one
  long text.
- Ctrl+C ends the program with one line and code 130, also in the middle of a request. The connection
  is closed at once, and no `close-session` is sent because of the stop. The device may keep the ended
  session for some minutes: this was seen on one switch.
- **In a `for ... parallel` loop, Ctrl+C does not stop the turns.** The stop waits until every turn has
  ended, those not yet started among them. So the devices still to come are contacted too, and on a
  long list that can take long. This holds for every command in such a loop, not for NETCONF only.
- On Windows, the other commands that connect, such as `ssh`, probably take Ctrl+C only when their
  attempt to connect ends. That is inferred, not tried.

### When it fails

| What happened | Error |
|---|---|
| The platform, the address, the port, the `timeout` or the way the path is written is not one Bogolang takes | `ValueError`, and nothing is sent for it |
| The device gives one module two namespaces | `ValueError` |
| The path given to `.rows`, `.value` or `.values` does not fit the answer: several values for `.value`, a key that no entry has, a place where a value is asked | `ValueError` |
| The device does not name the module, or `.value` finds nothing | `LookupError` |
| No connection, or no answer in time | `TimeoutError` |
| The connection or the session was refused or closed | `ConnectionError` |
| A host key refused, in a project with the rule | `HostKeyError`, a kind of `ConnectionError` |
| The login was refused | `PermissionError` |
| NETCONF is not there, the device refused the request, or its answer cannot be used or is too large | `RuntimeError` |
| The session was closed before the request, by `close()` or after a failure | `RuntimeError` |
| The computer has not enough memory for the answer, or a saved file is missing in a replay | `RuntimeError` |

When the device refuses a request, the session stays open. After any other failure of a request that
was sent, it is closed, so that a late answer is never taken for the next one: open a new session.
A device may close a session that was idle; the next request then says so. The one Junos switch that
was tried kept an idle session open for 30 minutes. A warning that comes with an answer is one line on
standard error, and the program goes on.

### Secrets

- A configuration can hold password hashes and keys. They stand in `.text`, in the values and in the
  saved files. Keep a saved folder as you keep a backup.
- On Junos, a user whose class has the permission `secret` gets the password hashes inside the answer.
  This was seen on one switch. A good answer is saved as it came, with every secret it holds.
- Bogolang itself writes the password of the login in no message and in no line of the run record. What
  a device can still show of it is at the end of this list.
- **Never write a password in a path.** Bogolang does not hide what the program itself writes there:
  it stands in the messages, in the run record and in the name of the saved file.
- When a device repeats the password in an error, the message shows `***`, and so does the saved
  file. If the password cannot be hidden in the file, the answer is not saved, and one line on
  standard error says so. That can also happen for an error that holds no password: with the
  password `my secret`, the word `mysecret` is enough.
- When a device repeats the password in a warning, the message shows `***`, and the answer is not saved.
- Two limits, in the messages and in the run record. A password that the device breaks with a sign such
  as a space of no width is not found. One that it breaks with a space, a tab or a line break shows its
  two halves.

### Replay and saved files

With `--replay FOLDER` nothing is contacted: no device, no jump host, and no login is read. The files
of a device are in `FOLDER/DEVICE/netconf/`, and `--save-replay` writes them:

| File | Holds |
|---|---|
| `hello.txt` | the capabilities of the device, one on each line. It is always needed |
| `get_config_ietf_interfaces_interfaces_41489723.xml` | the answer to `get_config("ietf-interfaces:interfaces")` |
| `get_config_all_da39a3ee.xml` | the answer to `get_config()` |
| `get_ietf_yang_library_85658f05.xml` | the YANG library, when it was read |

- The name is the request, the path in small letters with each run of other signs written `_`, cut
  at 80 signs, then `_` and the first 8 hex digits of the SHA-1 of the path, without its leading
  `/`. A missing file stops the program and names the file it needs.
- `[name=x]` and `[name="x"]` ask for the same thing, but they are two files.
- A second answer to the same request replaces the first file.
- An error of the device is saved too, and a replay gives the same error. An answer that was cut, too
  large or not usable is not saved. Nor is an error when memory runs short while its password is
  being hidden: one line on standard error says so.
- When a file cannot be written, the program stops with the error of the system.
- `--dry` does not stop a read: `netconf` then contacts the device. Add `--replay` to contact nothing.

The run record has one line for the opening, `netconf`, and one for each request, such as
`netconf get-config running ietf-interfaces:interfaces`. The read of the YANG library is the line
`netconf get ietf-yang-library`. A close that got no answer in 5 seconds is a failed line,
`netconf close-session`. A good close has no line.

### Not in this version

Reads of the datastores other than `running`; a `change` block on IOS-XE; the Junos
`show` commands over NETCONF (use `ssh`);
`get-schema`; notifications; NETCONF over TLS; a session that the device opens.

**NETCONF has met one device only:** a virtual Junos switch on Junos 26.2, from Windows, over IPv4, for
reads on 23 December 2026 and for the `change` block on 26 December 2026. What the reads gave agreed with
the command line of the switch. All the rest was tried only against test servers on the computer that
ran the tests, over `127.0.0.1` and `::1`. Not seen
on a device: the newer framing (base 1.1), the YANG library, an answer to a path with a module, IPv6, a
jump host, a large answer, Junos on hardware, and IOS-XE, whose part is written from the standards and
the maker's pages. Ctrl+C was tried with a stop sent by a program, never by a person at a keyboard. On
Windows, the first `bogo run` of a program took 1.6 to 2.4 seconds to end after a stop, and 1.6 to
1.8 seconds for a program with no NETCONF. See [not proven](not-proven.md#devices-and-sessions).

## The serial console

| Command | Gives |
|---|---|
| `serial(port_name: str, speed: int = 9600, platform: str = 'ios', login: str = 'default')` | `Session` |

- The session is the same as an SSH session: read-only, with `.show` and `.run`, and usable in
  `change on s:` (see [devices](devices.md) and [changes](changes.md)).
- It works on IOS and IOS-XE.
- A console that asks for no login works: with no login stored for the profile, the user and the
  password are empty and nothing is asked at the keyboard.
- The device is named after the port: `COM3`, or `ttyUSB0` for `/dev/ttyUSB0`. In a replay the
  saved outputs are in a folder of that name.
- The break key, ROMMON and password recovery are not in this version.

```bogo
s: Session = serial("COM3", speed=9600, platform="iosxe")
print(s.show("show version").text)
s.close()
```

**The serial console has never been tried on a real port.** See [not proven](not-proven.md).

## An inventory from an API

| Command | Gives |
|---|---|
| `inventory_api(url: str, token: str = '', fields: dict[str, str] \| None = None, verify: bool = True)` | `list[Device]` |

- The API must answer a JSON list of objects, or an object with one list of objects inside.
- `fields` maps a Bogolang field (`name`, `ip`, `platform`, `site`, `role`) to the API's name for
  it. Without it Bogolang looks for `name` or `hostname`, `ip`, `ip_address` or `address`, and
  `platform`, `site`, `role`. A key of `fields` that is not one of these five is a `ValueError`.
- Every other value goes to `d.extra`. One exception: when a field is mapped to another API
  name, an API value that bears the field's own name is dropped. With
  `fields={"name": "hostname"}`, an API key `name` is not kept anywhere: the field wins.
- The usual platform words of other tools are understood: `cisco_ios`, `cisco_xe`, `cisco_asa`,
  `cisco_nxos`, `cisco_wlc_ssh`, `ios-xe`, `nx-os`. A word the SSH package knows for another
  maker becomes `netmiko:NAME`, as in `inventory()`: `arista_eos` becomes
  `netmiko:arista_eos`. In both cases the API's own word is kept in `d.extra["api_platform"]`.
- **A word Bogolang does not know does not stop the list.** That device gets the platform `ios`,
  with the API's word in `d.extra["api_platform"]`. Check a device's platform before running
  commands on it. Each call that meets such words writes one line on the error output, for
  example: `inventory_api: 1 device(s) have a platform word that is not known (acme_os). They
  are taken as ios; the word is kept in api_platform.` At most five words are named, then `...`.
- The time limit is 30 seconds.

```bogo
devices: list[Device] = inventory_api("https://nms.example.com/api/v1/devices", token="nms",
                                      fields={"name": "hostname", "platform": "device_type"})
for d in devices:
    print(d.name, d.ip, d.platform, d.site, d.extra)
```

On the same saved answer as `http_get` above:

```
core-sw1 192.0.2.1 iosxe hq {'serial': 'FOC0001', 'api_platform': 'cisco_xe'}
edge-fw1 192.0.2.3 asa hq {'serial': 'JAD0002', 'api_platform': 'cisco_asa'}
dist-sw9 198.51.100.9 ios north {'serial': 'XYZ0003', 'api_platform': 'acme_os'}
```

`dist-sw9` has a word no rule knows, so it became `ios`, and the line above about `acme_os` was
written on the error output. The file sources (`.csv`, `.xlsx`,
`.yaml`) are read by `inventory(path)`, on the [devices page](devices.md).

## Service checks

| Command | Gives, beside `.ok`, `.error` and `.time` |
|---|---|
| `cert_check(host: Host, port: int = 443, timeout: Duration = 5s)` | `CertCheck`: `.expires: Moment \| None`, `.days_left: int`, `.subject`, `.issuer`, `.names: list[str]`, `.trusted: bool`, `.self_signed: bool` |
| `http_check(url: str, timeout: Duration = 10s, verify: bool = True)` | `HttpCheck`: `.status: int` |
| `dns_check(name: str, server: Host \| None = None, kind: str = 'A', timeout: Duration = 2s)` | `DnsCheck`: `.answers: list[str]` |
| `ntp_check(server: Host, timeout: Duration = 2s)` | `NtpCheck`: `.offset: Duration`, `.delay: Duration`, `.stratum: int` |
| `sip_check(host: Host, port: int = 5060, transport: str = 'udp', timeout: Duration = 2s)` | `SipCheck`: `.status: int`, `.reason: str`, `.server: str` |

**A check never stops the program because the service is down.** It gives `.ok` false and the
reason in `.error`. A result is true or false by itself: `if http_check(url):` means `.ok`.
Only a fault of the program (a port out of range, an unknown DNS kind, an unknown transport)
raises an error.

- `host` and `server` take a name, an address or a `Device`. For a name with several addresses,
  the TCP checks (`http_check`, `cert_check`, and `sip_check` over TCP) try each address in turn,
  as the system connects. The UDP checks (`ntp_check`, `sip_check` over UDP) and the server of
  `dns_check` use the first address only.
- `.time` is how long the answer took.
- `cert_check` reads the certificate even when this computer does not trust it, and says so in
  `.trusted`. `.ok` is true when a certificate was read and has not expired. An expired
  certificate keeps its values, with `.ok` false. `.days_left` counts whole days, rounded down.
  `.self_signed` means the subject and the issuer are the same name.
- `http_check` is `.ok` for a status below 400. It sends no token.
- `dns_check` asks the server given, or the computer's own when none is given. The kinds are
  `A`, `AAAA`, `PTR`, `MX`, `NS`, `TXT`, `CNAME` and `SOA`. For `PTR` the name may be an
  address. A name with no record of the kind asked is `.ok` false.
- `ntp_check`: `.offset` is this computer's clock against the server. A server that says its own
  clock is not set is `.ok` false.
- `sip_check` sends one OPTIONS request, which asks a SIP device what it supports and changes
  nothing. Any SIP answer makes `.ok` true, `100 Trying` included: the status says the rest.
  `transport` is `"udp"` or `"tcp"`.

```bogo
site: HttpCheck = http_check("https://portal.example.com/")
cert: CertCheck = cert_check("portal.example.com")
if not site:
    print("portal down:", site.error)
if cert.ok and cert.days_left < 30:
    print("certificate expires in", cert.days_left, "days")
print(dns_check("portal.example.com", server=192.0.2.53))
print(ntp_check(192.0.2.123).offset)
print(sip_check(192.0.2.20).status)
```

`dns_check`, `ntp_check` and `sip_check` take an IPv6 address the same way: the check goes over
IPv6. An IPv6 address is written `ip"..."`.

```bogo
print(dns_check("portal.example.com", server=ip"2001:db8::53", kind="AAAA"))
print(ntp_check(ip"2001:db8::123").offset)
print(sip_check(ip"2001:db8::20").status)
```

In a replay each result is read from `FOLDER/checks/`, and `http_check` from `FOLDER/web/`. A
missing saved answer is an error, not a failed check. Each check is a line of the run record.

Limits: no check has met a real server, a real certificate store, the DNS of a real computer or
a real SIP device. Over IPv6 the three checks were tried only against this computer's own
address `::1`, with no server running there: each failed with its own reason, as over IPv4.
`cert_check` may fail on a very old device that speaks only TLS 1.0, because Python refuses
that version by default. An error of the operating system is shown in the
language of the computer.

## Capture files

| Command | Gives |
|---|---|
| `read_capture(path: str, limit: int = 0)` | `list[Packet]`: the whole file, or its first `limit` packets |
| `each_packet(path: str)` | the packets one by one, as they are read, for a file too large for memory |

`.pcap` and `.pcapng` files are read, IPv4 and IPv6. Bogolang reads capture files. It does not
capture: that needs a driver and administrator rights.

| Field of a `Packet` | Type |
|---|---|
| `.time` | `Moment`, in UTC as the file stores it, to the microsecond |
| `.length` | `Size`, the length on the wire, also for a packet the capture cut short |
| `.src_mac`, `.dst_mac` | `MAC \| None` |
| `.vlan` | `int \| None` |
| `.src`, `.dst` | `IP \| None`; for ARP the two addresses of the question |
| `.protocol` | `str`: `"tcp"`, `"udp"`, `"icmp"`, `"icmp6"`, `"arp"`, or the number as text |
| `.src_port`, `.dst_port` | `int \| None` |
| `.flags` | `str`, the TCP flags, such as `"SA"` |
| `.dscp`, `.ttl` | `int \| None` |
| `.payload_size` | `Size`, from the lengths the headers state |

- **Headers only.** DNS, SIP, HTTP and the other protocols above TCP and UDP are not decoded.
- A packet that cannot be decoded keeps its time and length, with the other values empty. A file
  cut short in its last packet ends the reading with no error.

```bogo
packets: list[Packet] = read_capture("trace.pcap")
for p in packets:
    print(p)
table(packets, ["time", "src", "dst", "protocol", "dst_port", "flags", "dscp", "length"])
for q in each_packet("trace.pcap"):
    if q.dst_port == 5060:
        print("SIP from", q.src, "payload", q.payload_size)
```

On a small file of three packets made for this page:

```
Packet(2026-11-18 11:06:40.000000 UTC 198.51.100.7:5060 > 192.0.2.20:5060 udp 76B)
Packet(2026-11-18 11:06:40.250000 UTC 198.51.100.7:51515 > 203.0.113.5:443 tcp S 54B)
Packet(2026-11-18 11:06:40.260000 UTC 203.0.113.5:443 > 198.51.100.7:51515 tcp SA 54B)
time                     src           dst           protocol  dst_port  flags  dscp  length
-----------------------  ------------  ------------  --------  --------  -----  ----  ------
2026-11-18 11:06:40 UTC  198.51.100.7  192.0.2.20    udp           5060           46  76B
2026-11-18 11:06:40 UTC  198.51.100.7  203.0.113.5   tcp            443  S        46  54B
2026-11-18 11:06:40 UTC  203.0.113.5   198.51.100.7  tcp          51515  SA       46  54B
SIP from 198.51.100.7 payload 34B
```

**No capture made by a real tool has been read.** Every test file was built from the format
documents. See [not proven](not-proven.md).
