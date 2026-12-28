# Watching and listening

This page covers the statements and commands that run over time: `watch` draws a value live,
`every` repeats a block, `alert when` raises and clears an alert, and the `on` blocks listen for
syslog, SNMP traps, NetFlow and sFlow. The examples [watch_alert](../examples/watch_alert) and
[syslog_listener](../examples/syslog_listener) use them.

Everything here only reads or listens. Nothing changes a device. The new words (`watch`,
`every`, `alert`, `per`, `on`, `port`, `address`, `matching`) are special only in their own
place; elsewhere they are ordinary names. The [language page](language.md) lists every new
statement.

## `every`

```bogo
every 1min:
    r: PingResult = ping(192.0.2.10)
    print(r.loss)
```

The block runs, waits until one period after the start of the last run, and runs again, until
the program is stopped or the block leaves with `break`. Ctrl+C ends the program (below,
[Stopped by Ctrl+C](#stopped-by-ctrlc)). In a replay an
`every` block still waits its period: a program that should end needs a `break`, or uses
`watch ... for` or `listen(duration)`.

## `watch`

```
watch EXPR every DURATION [for DURATION]
```

`watch` works the value out again at each period and draws it. It is one line, with no block.

```bogo
watch ping(192.0.2.10) every 1s for 10s
```

`ping` goes over IPv6 to an IPv6 address, so the same line watches one:

```bogo
watch ping(ip"2001:db8::10") every 1s for 10s
```

| The value | What is drawn |
|---|---|
| `PingResult` | loss and latency now, their lowest, average and highest, a small history line of the average latency; a turn with no reply is an `x` |
| A quantity or a number (`Rate`, `Power`, `Duration`, `Percent`, `int`, `float`) | the value now, lowest, average, highest, a history line |
| `bool` | yes or no, and the time of the last change |
| Text, or anything else | the value, and the time of the last change |
| `dict[str, V]`, with `V` one of the above | one line per key, so several hosts are watched at once; a key that goes away is shown once as gone |

- Without `for` the watch runs until Ctrl+C, and Ctrl+C ends the program. With `for 5min` the
  watch ends by itself and the program goes on. `every 2s for 5s` gives three readings and lasts
  5 seconds: a turn never starts once the time is up. `for 0s` gives one reading.
- At the end one line per name stays: the number of readings, the lowest, the average and the
  highest. It is printed on every end: the normal one, Ctrl+C and an error.
- An error while working out the value is shown in place of the value for that turn. The watch
  goes on, and the last line counts the turns with an error.
- On a terminal the drawing is redrawn in place. When the output is not a terminal (a file, a
  pipe), the watch prints one plain line per reading, with the time.
- The average of a power or a gain is the average of its dB figures, not of the milliwatts.

The example [watch_alert](../examples/watch_alert) watches a dict of losses, one key per host,
with `watch w.losses(w.hosts) every 1s for 3s`. Run with `--replay saved`, its output went to a
file, so it is the plain form:

```
18:15:14 192.0.2.10 0pct
18:15:14 198.51.100.20 50pct
18:15:15 192.0.2.10 0pct
18:15:15 198.51.100.20 50pct
18:15:16 192.0.2.10 0pct
18:15:16 198.51.100.20 50pct
192.0.2.10: 3 readings; lowest 0pct, average 0pct, highest 0pct
198.51.100.20: 3 readings; lowest 50pct, average 50pct, highest 50pct
```

### Stopped by Ctrl+C

A `watch` or an `every` with no end runs until Ctrl+C. Ctrl+C ends the program as a stop, not
as an error. What a stop owes still comes first, in this order: the summary of the watch, the
sentence of a `change` about its rollback ([Changes](changes.md)), and the run record. Then one
line on the error output, with no traceback:

```
bogo: stopped by Ctrl+C.
```

The exit code is 130, on Windows and on Linux. One key press is one stop: a second signal that
comes less than half a second after a stop is dropped, and a later one stops the program
again. Once the program is ending on a stop, it takes no other: its record, its line and its
exit code are not cut short. A program that catches `KeyboardInterrupt` itself keeps its own
end. A program that keeps listening at the end of `main` ends as before
([How the blocks run](#how-the-blocks-run)).

`watch` drew on Windows Terminal, and Ctrl+C was pressed there at a real keyboard, on 27
November 2026, before this end was made: it showed two tracebacks. With the released 0.2.0,
Ctrl+C at a real keyboard gave this end on 28 November 2026, in Windows Terminal and in the
classic Windows console.

## `alert when`

```
alert when EXPR for DURATION [per EXPR] [as NAME]:
    BLOCK
```

Inside an `every` block, the block of `alert when` runs once when the condition has been true
for the time given, and once when it clears.

- The condition is "true for 3 minutes" when it was true on every turn of the `every` block
  during 3 minutes. One false turn starts the count again. `for 0s` raises on the first true
  turn.
- A raised alert clears on the first false turn.
- **`per`** gives each value its own memory. One alert line inside a loop over devices serves
  every device, and each needs its own "true since when". The value after `per` is a `Device`, a
  text, an address or an interface. `Gi1/0/24` and `GigabitEthernet1/0/24` are one memory. The
  device `r1` and the text `"r1"` are two.
- **`as`** names an `Alert`, so the block knows why it runs:

| Member of `Alert` | Type | What it holds |
|---|---|---|
| `.raised` | `bool` | true for the raise, false for the clear |
| `.cleared` | `bool` | the opposite of `.raised` |
| `.since` | `Moment` | when the condition became true, in the zone of the computer |
| `.lasted` | `Duration` | from then to this turn, to the tenth of a second |

```bogo
hosts: list[IP] = [192.0.2.10, 198.51.100.20]
every 1min:
    for h in hosts:
        r: PingResult = ping(h)
        alert when r.loss > 5pct for 3min per h as a:
            if a.raised:
                webhook("noc", f"{h}: loss {r.loss} for {a.lasted}")
            else:
                webhook("noc", f"{h}: back to normal after {a.lasted}")
```

The check refuses, before the program runs:

```
error: alert when must be inside an every block
    An alert is tested again and again. Write it under: every 1min:
error: this alert is inside a loop and has no per
    One alert line then serves every turn of the loop and would mix them. Give each its own memory, for example: alert when r.loss > 5pct for 3min per d:
```

A `while` loop counts as a loop, as a `for` loop does. A `change` block inside an alert block is
refused too: an alert arrives when nobody is watching, and a change wants a person or a planned
window. The block can still tell a person, with `mail` or `webhook` (see
[tables, reports and mail](output-reports-mail.md) and [APIs](apis-platforms.md)).

`alert when` becomes an `if`, so `break` and `continue` written in its block act on the
engineer's own loop. Each raise and each clear is a line of the run record, naming the `per`
value, or `alert` when there is none.

Limits:

- The memory of an alert lives in the running program. When the program is stopped and started
  again, a raised alert is forgotten and its "cleared" block never runs.
- There is no separate "clear after" time. A value that swings around its limit raises at most
  once per period, because raising needs the whole period again.

The example [watch_alert](../examples/watch_alert) gave, on its saved answers (the second host
loses half its pings on every turn):

```
Alert when the loss stays above 5pct for 2s:
ALERT 198.51.100.20: loss 50pct for 2s
Done after 4 turns.
```

`a.lasted` is measured on the clock of the computer, even with `--replay`: an `every` block
still waits its period. On a slow or busy computer the alert line can say `2.1s` or `3s` in place
of `2s`, when a turn comes a little late.

## Listeners: `on syslog`, `on trap`, `on netflow`

```
on syslog|trap|netflow [port NUMBER] [address IP] from EXPR [matching STRING] [as NAME]:
    BLOCK
on syslog tcp port NUMBER [address IP] from EXPR [matching STRING] [as NAME]:
    BLOCK
```

**An `on` block stands in the body of a class, beside its methods.** Its listener opens when the
class is read, so before `main` is called. In a method, a loop or at the top of a file it is
refused:

```
error: an on block is written in a class, beside its methods
    Write it in the body of a class, outside every method, loop and block. It listens from the moment the class is read.
```

Inside the block, a field of the class is reached through the class: `SyslogListener.counts`.
An `on` line with a mistake that shows only when it runs (an empty `from` list, an address with a
zone, a port already taken) stops the program before `main`.

| Part | What it does |
|---|---|
| `tcp` | Syslog only, right after `syslog`: the listener takes syslog over TCP in place of UDP. See [Syslog over TCP](#syslog-over-tcp) |
| `port NUMBER` | The UDP port. Without it: 514 for syslog, 162 for traps, 2055 for NetFlow. With `tcp`, the TCP port, and it is required: makers send syslog over TCP to different ports, so there is no default |
| `address IP` | The one address of this computer to listen on. It stands after the port, or after the kind when no port is given. An IPv4 address (also `0.0.0.0`) hears IPv4 only, an IPv6 address (also `::`) IPv6 only. A link-local address, or an address with a zone, is refused. An address in the mapped form (`::ffff:192.0.2.1`) is its IPv4 address. Without it the listener opens on every address of the computer, IPv4 and IPv6 |
| `from EXPR` | Who is listened to: a `Device`, a list of devices, an `IP`, a `Net`, or a list of these. Required |
| `matching STRING` | Syslog: keeps the messages that hold this text, capitals as written. Traps: keeps the traps whose OID starts with these numbers. Refused on NetFlow |
| `as NAME` | The name the block gives the event |

About `from`:

- A packet from anybody else is dropped and counted. To listen to everybody, write
  `from [0.0.0.0/0, ip"::/0"]`: it must be written, it is never assumed. `0.0.0.0/0` alone is every
  IPv4 sender and no IPv6 one.
- A device is known by the address of its inventory line. A device that sends from another of
  its addresses is dropped. The cure is on the device (set its source interface) or in the
  program (give the `Net`).
- **The sender address of a UDP packet can be forged.** `from` is a filter, not a proof. For this
  reason a `change` block inside an `on` block is refused. The sender of a TCP connection is set by
  the handshake, so it is harder to forge than a UDP one, but `from` is still a filter and not a proof.
- **IPv4 and IPv6.** With no `address`, one socket hears both families. An IPv6 device, address or
  net in `from` is heard like an IPv4 one. A `from` of IPv6 entries only works as any other. With a
  saved event from `2001:db8::5`, a block `on syslog from [ip"2001:db8::5"] as e:` that prints
  `e.source` and `e.message` gave:

  ```
  got 2001:db8::5 Configured from console by netops on vty0 (2001:db8::50)
  ```

- **An IPv4 sender is shown as IPv4.** On the socket of both families an IPv4 packet arrives as
  `::ffff:192.0.2.1`. Bogolang shows and matches it as `192.0.2.1`, as before, in `.source`, in the
  saved files and in `from`.
- **The zone of a link-local sender is dropped.** A packet from `fe80::db8:1` on a link of this
  computer is shown and matched as `fe80::db8:1`, with no `%eth0` or `%12`. So `from
  ip"fe80::db8:1"` hears it, and a saved file is the same on every system. The cost: two devices on
  two links of this computer with the same link-local address are one sender for the listener.
- A `from` entry or a device address with a zone stops the program before `main`, since a
  listener does not tell one link from another:

  ```
  ValueError: on syslog: fe80::db8:1%eth0 in from, which carries a zone (%eth0). A listener does not tell one link from another: write the address without its zone, fe80::db8:1.
  ```

  A link-local `address` to listen on is refused the same way in this version:

  ```
  ValueError: on syslog: address fe80::1 is a link-local address. A listener does not take one in this version: give a global address of this computer, or no address to hear every one.
  ```

  An `address` with a zone is refused too, even when it is not link-local:

  ```
  ValueError: on syslog: address 2001:db8::1%eth0 carries a zone (%eth0). A listener does not take a zone: write the address without it, 2001:db8::1.
  ```

- A `Net` inside `::ffff:0:0/96` in `from` matches no sender, since an IPv4 sender is never shown in
  the mapped form. Write the IPv4 net.

- On a computer where IPv6 is switched off, a listener with no `address` falls back to IPv4. When
  its `from` names an IPv6 entry, one line on standard error says that nothing from those entries
  can arrive.

About ports: Linux lets only an administrator open a port below 1024, and another program may
already hold a port. Both give an error that names the reason and offers a port 5000 higher,
such as `on syslog port 5514`. A listener with no `address` now stops with "another program
already holds it" when a program holds its port on one address only (`127.0.0.1`, `::1` or `::`),
where 0.3.0 shared the port on Windows. On Windows a program that asks for the port after a
Bogolang listener is refused. In a live run, two `on` lines on one port of one transport stop the
program at the second; a UDP listener and a TCP listener may use the same port number; under `--replay` no port is opened, so they are not refused. When a
listener opens it prints one line on standard error, with its kind, its port and the families it
hears (`IPv4 and IPv6`, `IPv4 only` or `IPv6 only`), and says that a silent listener is most often
the firewall of the computer. Bogolang does not touch that
firewall.

### How the blocks run

- **One block runs at a time**, in the order the events arrived, while the rest of the program
  goes on.
- At most 10,000 events wait for the blocks. More are dropped and counted in `.too_many`.
  Memory cannot fill up.
- An error in a block stops the handling of that one event. It is shown with the event, the
  listener goes on, and `bogo run` ends with a failure code.
- When the program reaches the end of `main` with a listener open, it keeps listening until
  Ctrl+C, and says so.

### Syslog

The block gets a `SyslogEvent`: a `LogEvent` (see [logs and topology](logs-topology.md)) with
`.source: IP` and `.received: Moment`, both always known.

- Every message is an event, from any maker, in the old form (RFC 3164, with the Cisco variants)
  and the new one (RFC 5424). A packet with no priority at its head is unreadable. In the RFC 5424
  form, when the message carries no Cisco code, its message id (such as `UI_COMMIT`) is in `.code`
  and `.mnemonic`, as the Junos reader of `show log` does; a message id of `-`, or one with a character
  that is not printable ASCII, leaves them empty. A device was seen to send a message id longer than
  the 32 characters RFC 5424 allows; Bogolang keeps it. The
  structured data is in `.raw` only.
- `.severity` comes from the priority, so it is always a number here. When a Cisco code and the
  priority give two severities, `.severity` is the priority's and `.code` keeps the code as
  written.
- `.facility` is the facility of a Cisco code when the message has one; otherwise the program
  that wrote the line (`sshd`), or the standard name of the facility number (`local7`).
- `.device` is the inventory name when the sender is a device of the `from` list, else the host
  name written in the message.
- `.time` is the time the device wrote, read in the zone of this computer when the message names
  none. When the message has no readable time it is the arrival time. Times are shown in the
  zone of the computer.

### Syslog over TCP

`on syslog tcp port 6514 from devices as e:` takes syslog over TCP. The block gets the same
`SyslogEvent` as over UDP, and `from`, `matching`, the queue and the saved files work the same way.

- `port` is required with `tcp`. A header without it is refused: `on syslog tcp needs a port`.
  `on trap tcp` and `on netflow tcp` are refused too: only syslog comes over TCP.
- A connection from a sender that `from` does not accept is closed at once, and counts 1 in
  `.not_from`.
- Each connection is cut into messages by its framing (RFC 6587), chosen frame by frame by its first
  byte: a digit is octet counting (the length, one space, the message), `<` is a message ended by a
  line feed. An empty line between line-end messages is skipped: it is no message and counts nothing.
  Any other first byte ends the connection, and counts 1 in `.unreadable`.
- Limits, each counted: a message of at most 65 535 bytes (a longer length, a length of more than 5
  digits, or a line with no line feed within that size ends the connection, 1 `.unreadable`); at
  most 500 connections at once per listener, on every system, one more is closed at once and counts
  1 in `.too_many`; a message that
  has started and not ended within 30 seconds ends its connection, 1 `.unreadable`. A quiet
  connection between messages is kept as long as the sender keeps it. A connection that ends in the
  middle of a message counts 1 in `.unreadable`.
- `.received` counts whole messages. A refused or closed connection is not in `.received`.
- One block hears one transport. A program that wants both writes two blocks, `on syslog port 514`
  and `on syslog tcp port 6514`, on the same port number if it likes. Bogolang does not remove
  copies: the same event can come twice when a device sends it over UDP and TCP, or over two
  connections.
- The text of the count of a TCP listener says `syslog TCP port N`, and its last part says `dropped
  because the blocks were too slow or more than 500 connections were open at once`.
- Syslog over TLS is not in 0.4.0.

### Traps

The block gets a `Trap`:

| Field | Type |
|---|---|
| `.source` | `IP` |
| `.device` | `str`, the inventory name of the sender, or empty |
| `.oid` | `str`, which trap it is, in numbers |
| `.uptime` | `Duration \| None` |
| `.values` | `list[SnmpValue]` |
| `.received` | `Moment` |

- Version 1, version 2c and version 3 traps are read. A version 2c inform is answered, so the device
  does not send it again.
- When a version 2c SNMP login is stored for the device, the community of the trap must match.
  If not, the trap is counted as "not from". The community is never shown.

**Version 3 traps.** A version 3 trap is read only from a `Device` of `from` that has a stored
version 3 login: the login of `bogo login --snmp PROFILE` that `snmp_get` uses for that device. One
login per device: the user that sends the traps must be the user that `snmp_get` polls with. Nothing
else is written in the program, and no engine ID is configured: it is read from each trap.

- The kinds read are SHA-1 with AES-128, and SHA-1 with no privacy. A device whose stored login is of
  another kind (MD5, SHA-256, SHA-512, AES-256, DES, or no authentication) has its version 3 traps
  dropped and counted in `.not_from`.
- A trap is handed to the block only when it is shown to come from the device: the same user, the
  same security level as the stored login, and a tag that verifies with its password. A trap of a
  lower level than the login (for example with no privacy when the login has it) is dropped, so
  nobody can step the level down. Each failure counts 1 in `.not_from`, as a wrong community does,
  and says nothing on the error output.
- **What the check proves.** The tag proves that the sender knows the password of the login. An
  engine ID belongs to the first device seen with it in this run: a trap that verifies but comes
  from another device with that engine ID counts in `.not_from` and changes nothing. The IPv4 and
  IPv6 addresses of one device, written as two entries with the same name, share its engine ID. What
  stays open: the first trap of an engine sets everything, so it is trusted on first use; and a copy
  of a real trap sent again within the time window below still passes.
- Two devices with one engine ID (two machines copied from one image, for example) cannot both be
  read: the version 3 traps of the one seen second count in `.not_from` for the whole run. Give each
  device its own engine ID.
- A trap that verifies but does not decrypt to a whole SNMP message counts 1 in `.unreadable`.
- **The time window.** Each trap carries the device's boot count and its time since that boot.
  The first trap that verifies from an engine sets them; after it a trap is dropped (`.not_from`)
  when its boot count is lower, or equal with a time more than 150 seconds behind the latest seen.
  A higher boot count is taken, as a restart of the device. So a copy of a trap sent again within
  150 seconds still passes, as RFC 3414 allows, and so does a copy sent after the program started
  again: what was seen is kept in memory only, for one run. The clock of this computer is not used.
- A version 3 inform is not read. Before an inform, a device asks the receiver for its engine ID with
  a request that carries no engine ID and no user. Bogolang has no engine of its own and does not
  answer: that request counts in `.not_from`. So a version 3 inform is not expected to arrive; one
  that does counts in `.unreadable` and is not answered.
- An `IP` or `Net` entry of `from` has no login, so its version 3 traps count in `.not_from`. Name
  the device instead.
- A device with a version 3 login that sends version 2c traps is still accepted by its address,
  as before. So a forged version 2c trap with the device's address is read as from the device, and a
  block cannot tell a version 2c trap from a version 3 one. To rely on version 3, turn version 2c traps
  off on the device.
- The trap is the same `Trap` as for version 2c, with the same kinds of values. Nothing of the
  keys or of the encrypted packet is kept in it, in the saved files or in the run record.

### NetFlow and sFlow

The block gets a `Flow`, one per flow record, or one per flow sample of sFlow:

| Field | Type |
|---|---|
| `.exporter` | `IP` |
| `.src`, `.dst` | `IP \| None` |
| `.src_port`, `.dst_port` | `int` |
| `.protocol` | `str`: `"tcp"`, `"udp"`, `"icmp"`, or the number as text |
| `.bytes` | `Size` |
| `.packets` | `int` |
| `.start`, `.end` | `Moment \| None` |
| `.in_if`, `.out_if` | `int`, the SNMP numbers of the interfaces |
| `.tos` | `int` |
| `.next_hop` | `IP \| None` |
| `.received` | `Moment` |
| `.sampling_rate` | `int`: N when the exporter took one packet in N, 0 when it did not say |

- NetFlow version 5, version 9, IPFIX and sFlow version 5 are read.
- Versions 9 and IPFIX describe their records in a template the exporter sends from time to
  time. Records that arrive before their template cannot be read: they are counted in
  `.unreadable`.
- A value the exporter does not send is empty or zero. Nothing is guessed.
- Many routers export one packet in N. `.bytes` and `.packets` are what the exporter wrote:
  Bogolang does not multiply them. `.sampling_rate` gives N when the exporter sends it: sFlow
  always does, NetFlow version 5 in its header (0 there means not sampled, or not said). NetFlow
  version 9 and IPFIX send it in option records, which Bogolang does not read: 0.
- The block runs once per record. Bogolang is a tool to look at flows, not a flow collector for a
  whole network.

sFlow version 5 comes in on the same listener: the first bytes of a datagram say whether it is
NetFlow, IPFIX or sFlow, so one `on netflow` hears them all. Devices send sFlow to port 6343 by
default, and NetFlow often to 2055; write the port they use: `on netflow port 6343 from switches as f:`.

- An sFlow device does not send flows. It sends one packet in N, cut to its first bytes (often
  128). Each flow sample is one `Flow`, and that `Flow` is one sampled packet, not a flow:
  `.packets` is 1. It is read from those bytes: the addresses, the ports, the protocol and `.tos`
  (the whole byte, ECN included). `.bytes` is the length of the IP packet written in its header,
  as NetFlow counts bytes; when the header says 0, it is the frame length the sample states.
- To estimate the traffic, a script multiplies `.bytes` and `.packets` by `.sampling_rate`: one
  sample at a rate of 100 stands for about 100 packets. Bogolang multiplies nothing.
- `.in_if` and `.out_if` are the SNMP numbers of the interfaces, or 0 when the sample gives no
  single interface number: a word of another format than 0 (a dropped packet, several output
  interfaces), or the value 0 or `0x3FFFFFFF`, neither of which is an interface number. The lab
  switch wrote the output of a broadcast frame in format 2, so its `.out_if` is 0.
  `.start`, `.end` and `.next_hop` are `None`.
- Counter samples (the interface counters that switches also send) are skipped, as are records of
  other kinds. A sampled frame that is neither IPv4 nor IPv6 (ARP, for example) gives no `Flow`,
  and the next raw header record of the same sample, if any, is read instead. An IP header cut
  short inside an Ethernet frame gives no `Flow` either. None of them counts as unreadable.
- `.exporter` is the address the datagram came from, as for NetFlow, and `from` filters on it.
  The agent address written inside the datagram is not used.
- A datagram with a length or a count that does not fit the bytes received, or with a sampled
  header that cannot be read (shorter than its link header), counts 1 in `.unreadable`, and none
  of its samples reaches the block.

### A program with three listeners

```bogo
edition 2027


class Listeners:
    routers: list[Device] = [Device(name="edge-rt1", ip=192.0.2.254, platform="iosxe")]

    on syslog port 5514 address 192.0.2.1 from 192.0.2.0/24 matching "UPDOWN" as e:
        print(e.device, e.code, e.message)

    on trap port 5162 from routers matching "1.3.6.1.6.3.1.1.5" as t:
        print(t.device, t.oid, len(t.values))

    on netflow port 9995 from 0.0.0.0/0 as f:
        if f.dst_port == 443:
            print(f.src, f.dst, f.bytes, f.packets)

    @staticmethod
    def main(args: list[str]) -> None:
        for c in listen(10min):
            print(c)
```

## `listen` and `stop_listening`

| Command | Does |
|---|---|
| `listen(duration: Duration \| None = None)` | waits here while the listeners work: for that long, or until Ctrl+C or `stop_listening()`. Gives a `list[ListenCount]`, one per listener |
| `stop_listening()` | closes every listener. May be called from inside a block. Events that still wait are not handled |

After `listen` returns, the listeners are closed; a program that wants to listen again opens them
again. At the end of `listen(duration)` the blocks first finish what already waits. With no
listener open, `listen` returns an empty list at once and does not wait. A duration below zero
is a `ValueError`.

| Member of `ListenCount` | What it counts |
|---|---|
| `.kind`, `.port` | which listener |
| `.received` | packets that arrived; for syslog over TCP, whole messages |
| `.handled` | events a block ran for |
| `.not_from` | packets dropped: the sender is not in `from`; for TCP, connections refused; a version 3 trap not shown to come from the device |
| `.not_matching` | events dropped by `matching` |
| `.unreadable` | packets, or NetFlow sets of records, that could not be read; for TCP also connections cut by a limit or ended in the middle of a message |
| `.too_many` | events dropped because the blocks were too slow; for TCP also connections closed over the limit |

Two kinds of event are in none of these counts but `.received`: an event whose block raised
an error (the error is written on the error output, and the program goes on), and an event
that still waited when `stop_listening()` was called.

## Replay and dry run

- **`--replay FOLDER`**: no port is opened. Each listener reads its events from
  `FOLDER/listen/syslog.txt`, `syslog-tcp.txt` (`on syslog tcp`), `trap.txt` or `netflow.txt`, passes them through the same `from`
  and `matching`, and runs the blocks. `listen` returns when every saved event has been handled,
  whatever its duration. Nothing is dropped for speed. A listener with no saved file stops the
  program with an error that names the missing file: a misspelt folder must not look like a
  quiet network.
- `--save-replay FOLDER` writes those files from a live run. An event is saved after `from` and
  before `matching`, so a replay can try another `matching`. A community never enters a saved
  file.
- `watch` has no replay of its own: the commands inside it, such as `ping`, read their saved
  answers. The service checks read saved answers too.
- **`--dry`**: listening changes nothing, so it runs. A `webhook` or a `mail` in a block is shown
  and not sent.
- The run record gets one line when a listener opens and one when it closes, with its counts;
  not one line per event.

The example [syslog_listener](../examples/syslog_listener) counts the events of two devices, with
`on syslog port 5514 from devices as e:`, and prints those of severity 3 or worse. Its saved
file holds eight events, one of them from a sender not in `devices`. Run with `--replay saved`,
it gave:

```
Serious events as they arrive:
2027-01-15 09:02:13 +01:00  core-sw1  LINK-3-UPDOWN: Interface GigabitEthernet1/0/24, changed state to down
2027-01-15 09:04:42 +01:00  edge-rt2  LINK-3-UPDOWN: Interface GigabitEthernet0/0/1, changed state to down
2027-01-15 09:05:10 +01:00  edge-rt2  LINK-3-UPDOWN: Interface GigabitEthernet0/0/1, changed state to up

8 received, 7 handled, 1 from other senders, 0 unreadable

   1  core-sw1 severity 3
   3  core-sw1 severity 5
   2  edge-rt2 severity 3
   1  edge-rt2 severity 6
```

The times are in the zone of the computer that ran it (UTC+1 here).

## Limits

- One device only has sent syslog messages and version 2c traps to a listener: one virtual Junos
  switch of one release, over IPv4, in a lab. The readers of this version were also run on its
  saved packets: the IPv6 files fed through the listener as if they came from a link-local sender
  with a zone, the IPv4 files in the mapped form (`::ffff:a.b.c.d`). Its sFlow datagrams (flow and
  counter samples, sent over IPv4) were read by the sFlow reader, and one was fed to a listener on
  `127.0.0.1` and `::1`. No device has sent a packet to a listener of this version over IPv6: the
  socket of both families was tried on this computer only (`127.0.0.1` and `::1`). No device has sent NetFlow or sFlow to a listener of Bogolang. The other packets of the
  tests follow the published forms; real makers bend them.
- No program has listened on port 514 or 162. The tests use high ports.
- The answer to an inform was checked with the SNMP package, not by a device that stopped
  sending.
- The speed of NetFlow under a real, busy exporter is not measured. Ctrl+C on a listening program
  was not pressed on a real keyboard.
- Syslog over TCP: octet counting was proven on one virtual Junos switch of one release, 2 509
  messages over TCP, to a capture program. The streams it sent were fed to a listener of this
  version here, chunk by chunk as they were saved, over a connection on `127.0.0.1` and `::1`; no
  device has sent a TCP stream to a listener of Bogolang over a real network. Framing by line end
  is built from the RFC only: no device packet is behind it.
- Version 3 traps: one virtual Junos switch of one release sent 54 of them, SHA-1 with AES-128, over
  IPv4 and IPv6, to a capture program. In a private trial kept out of the repository, because a real
  packet could help to find its keys, the reader of this version read those 54 packets: 54 of 54
  verified and decrypted, and the 26 that have a version 2c twin gave the same `Trap` as the twin.
  That trial called the reader, not a listening socket. No device has sent a version 3 trap to a
  listener of Bogolang; the tests send traps built with the SNMP package to a listener on `127.0.0.1`
  and `::1`. No inform, no other kind, no second engine and no engine discovery was seen.
- sFlow: one virtual switch of one release, flow samples of frames that entered its port and were
  addressed to the switch itself or broadcast. Not proven: frames that pass through a switch to
  another host, samples taken as a frame leaves a port, sFlow over IPv6, another maker. The
  expanded flow sample, the raw IPv4 and IPv6 headers, an interface word of format 1 and the
  value `0x3FFFFFFF` are built from the sFlow text only. The speed under a busy switch is not
  measured.
- No syslog over TLS, no sFlow counters. A link-local `address` is not taken.

See [not proven](not-proven.md).
