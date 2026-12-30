# Changes: the change block

This page covers the one way a Bogolang program changes a device: the `change on` block, with
its `apply`, `rollback` and `verify` sections. It says what happens at each step, what happens
when a test fails, and how to try a change with nothing sent.

Example: [`change_vlan`](../examples/change_vlan).

## Try it first, with nothing sent

Run every new change program like this first:

```
bogo run --dry --replay saved change_vlan.bogo
```

- `--dry` prints the lines each change would send, and sends none of them. No session is opened
  for the change and no `verify` line is run.
- `--replay saved` answers every read from saved outputs, so no device is contacted at all,
  not even for the read-only commands before the change.

`--dry` alone still opens read-only sessions for the reads the program makes outside the
change blocks. `--replay` alone sends nothing either, but it runs the whole sequence on the
saved outputs: see [A change under --replay](#a-change-under---replay).

From [`change_vlan`](../examples/change_vlan), run as above:

```
DRY RUN: change on core-sw1. Nothing is sent.
  apply:
    vlan 30
     name CAMERAS
    interface GigabitEthernet1/0/2
     switchport trunk allowed vlan add 30
  rollback:
    interface GigabitEthernet1/0/2
     switchport trunk allowed vlan remove 30
    no vlan 30
core-sw1: VLAN 30 would be added, nothing was sent
access-sw3: VLAN 30 is already there, nothing to do
```

## The block

```bogo
edition 2027


class AddVlan:
    """Adds one VLAN to one switch and allows it on the uplink."""

    @staticmethod
    def main(args: list[str]) -> None:
        sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
        vid: int = 30
        trunk: Intf = Intf("Gi1/0/2")
        change on sw:
            apply:
                vlan {vid}
                 name CAMERAS
                interface {trunk}
                 switchport trunk allowed vlan add {vid}
            rollback:
                interface {trunk}
                 switchport trunk allowed vlan remove {vid}
                no vlan {vid}
            verify:
                any(v.vlan_id == str(vid) and v.vlan_name == "CAMERAS" for v in show("vlan brief").table())
                vid in VlanSet(show(f"interfaces {trunk} trunk").text.split("Vlans allowed on trunk")[1].split()[1])
        word: str = "would be added" if dry_run() else "added"
        print(f"{sw.name}: VLAN {vid} {word}")
```

- The target after `on` is a `Device`, a session open with `ssh(...)`, or on Junos with `netconf(...)`.
- `apply` and `rollback` hold device text: the lines go to the device as written, with their
  own indentation kept. A line that starts with `#` is device text there too.
- `{expr}` puts a value into a line. It may be text, a whole number, or an address type: `IP`,
  `Net`, `IfAddr`, `MAC`, `Intf` or `VlanSet`. A quantity such as `20Mbps` is refused, and so is
  a `Secret`. `{{` and `}}` send a real brace.
- A value of several lines on a line of its own is sent as several lines. So `apply:` can hold
  just `{t.fill(d)}`, a filled template (see [config-audit-templates.md](config-audit-templates.md#templates)).
- `verify` holds tests, one per line. Each must be true. `show(...)` there reads the device being
  changed; an `Output` can be tested with `in`, which looks for a piece of text: `30` is in `300` too.
  The trunk test above reads a list of one line; [the example](../examples/change_vlan) reads a longer one.
  A `#` line in `verify` is a comment. On IOS, IOS-XE, ASA and NX-OS such a read waits for the prompt
  the device showed last, after the echo of the command. Bogolang writes nothing but the command, and
  a log message the device prints in that moment is never taken for the prompt.

The same block works with IPv6: the device may be reached at an IPv6 address, and `{expr}` puts
an IPv6 address into a line as Python writes it, in small letters and in its shortest form. IOS-XE
writes the IPv6 addresses of its interfaces in capitals (seen on one virtual release). Other lines,
as `ntp server`, are expected to be the same and were not seen. So `verify` compares capitals:

```bogo
sw: Device = Device(name="core-sw1", ip=ip"2001:db8::11", platform="iosxe")
server: IP = ip"2001:db8::41"
change on sw:
    apply:
        ntp server {server}
    rollback:
        no ntp server {server}
    verify:
        str(server).upper() in show("running-config | include ntp")
```

A session to an IPv6 address was tried only to this computer (`::1`), never to a device: see
[not-proven.md](not-proven.md#devices-and-sessions).

### What the check refuses

`bogo check` and `bogo run` refuse these before the program starts:

- a change with no `apply` lines, or with no `rollback` or an empty one
- sections in another order than `apply`, `rollback`, `verify`, one written twice, or any other line at their level
- after `as`: no plain name, more words after it, `show`, a name that starts with `__bogo_`, or a
  name also used in the header (rule 8.8.9 of [the language reference](language-reference.md))
- a change inside a `retry` block: sending a change again is not a way to mend it
- a `Secret` in device text, a `{` that is not closed, a `}` alone, an empty `{}`

```
norb.bogo:8:9: error: this change has no rollback
    change on sw:
    ^^^^^^^^^^^^^
    A change is refused unless it says how to undo it.
    Write it as:
      change on d:
          apply:
              (device lines)
          rollback:
              (device lines)
          verify:
              (tests, one per line)
```

A change with no `verify` gives a warning and still runs: without a test, a change that went
wrong is not noticed and not rolled back.

## What happens, step by step

Nothing is sent while the block is read. The change starts when the `verify` section opens,
or at the end of the block when there is none. Then, in this order:

1. **Dry run.** Under `--dry`, under `bogo test`, and in a packed program started with `--dry`:
   print the lines, send nothing, stop here.
2. **Backup.** Read the running configuration and keep it in a folder `backups` beside the
   program, as `DEVICE_YYYYMMDDTHHMMSSZ.cfg` (UTC time). No file is written under `--replay`.
   When the device refuses the read of the backup, the change stops before any line is sent: a
   refusal is no backup. The warning of the refused read is printed, no backup file is written,
   and the message is "The change on NAME failed: the device refused the backup read `show
   running-config` (the words of the device). Nothing was changed: no line of the change was
   sent, and no backup was written." The message names the platform's own read (on Junos
   `show configuration`). This holds under `--replay` too.
3. **Timer.** With `revert_after`, arm the device's own timer (below).
4. **Apply.** Open configuration mode once, send the `apply` lines one at a time, and read the
   answer of the device to each. A line the device refuses stops the sending there; the lines
   after it are not sent. Then leave configuration mode with `end`; a refused `end`, or an `end`
   after which the prompt still shows configuration mode, stops the change as a refused line
   does. See
   [What the device answers](#what-the-device-answers).
5. **Verify.** Run each `verify` line.
6. **Confirm.** All true: the change is done. With a timer, `configure confirm` stops it. When
   the device does not take the confirmation, the change is not done: see
   [When a change fails](#when-a-change-fails).
7. **Roll back.** A false `verify` line, a `verify` line that raises an error, or a line the
   device refuses: send the `rollback` lines, then raise a `ChangeError`. A stop from outside
   after the apply lines went in (Ctrl+C, or an error raised by the program's own code inside
   the block): send the `rollback` lines, write on the error output the one sentence that says
   whether they went in, and let the stop go on. No `ChangeError` is raised then: Ctrl+C stays
   a `KeyboardInterrupt`.

On every platform but Junos, the `apply` and `rollback` lines are sent as written, with no
test of their first word.

**A line the device answers with a question is not for a `change` block.** Some lines make a
device ask, with `[confirm]` or `[yes/no]`. Bogolang does not answer a device. It waits 120
seconds for the prompt, then counts the session as failed, and the rollback follows.

**A line that opens a text with no prompt is not for a `change` block either.** Some lines make the
device wait for a text and give no prompt until it ends: `crypto pki certificate chain`, and on IOS,
IOS-XE and NX-OS a `banner` line whose closing mark is not on the same line, such as `banner motd ^`.
Each such line waits its 120 seconds, is cut short, and the rollback follows. That is safe, but such a
change can never succeed: put a certificate, or a banner of several lines, on the device in its own
way. A banner of one line with its mark at both ends, such as `banner motd #Authorised use only#`, is
an ordinary line. On an ASA each `banner` line is one line with no mark, and a change can carry it. Its
rollback needs care: `no banner motd` removes every `motd` line, so a rollback that restores the old
banner writes `no banner motd`, then each old line. The ASA and NX-OS forms are from the maker's page;
for IOS and IOS-XE only a summary of it was read. No device was asked.

**A line that leaves configuration mode stops the change.** An `apply` line such as `end`, or `exit`
at the top of configuration mode, takes the device out of configuration mode, and the lines after
it would go out as commands. After each `apply` and `rollback` line Bogolang reads the prompt. When
it is no longer one of configuration mode, no line after it is sent, and no
`end` either. A prompt with a part in brackets is one of configuration mode, whatever the
brackets hold: `R1(config-if)#`, and also the places where the prompt does not hold the word `config`, such as
`R1(dhcp-config)#` after `ip dhcp pool` or `R1(ca-trustpoint)#`. Only a prompt with no brackets is
outside: `R1#`, `R1>`, or on an ASA `fw1/ctx#`. For the `apply` lines the message is "The change on NAME failed: the apply line
`exit` left configuration mode after 2 of 3 apply lines went in (the prompt after it is R1#)."
and the rollback follows. For the `rollback` lines see the table below.

The order on Junos is different; see [Changes on Junos](#changes-on-junos).

## When a change fails

A failed change raises `ChangeError`:

| Field | Meaning |
|---|---|
| `str(e)` | What went wrong, and whether the rollback was sent |
| `e.device` | The name of the device |
| `e.rolled_back` | True when every rollback line was sent and taken |

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
try:
    change on sw:
        apply:
            vlan 30
             name CAMERAS
        rollback:
            no vlan 30
        verify:
            any(v.vlan_id == "30" and v.vlan_name == "CAMERAS" for v in show("vlan brief").table())
except ChangeError as e:
    print(e)
    if not e.rolled_back:
        print(f"check {e.device} by hand now")
```

The message of a false `verify` line, from the run under `--replay` shown further down:

```
The change on sw1 failed: the verify line `any(v.vlan_id == "30" and v.vlan_name == "CAMERAS" for v in show("vlan brief").table())` is false. The rollback lines were sent.
```

When the rollback itself does not go through, the message says how far it got, `rolled_back` is
false, and it tells you whether the device's own timer will take the change back or whether you
must check the device by hand ("No timer was set on the device: check it by hand now."):

| How the rollback ended | What the message says after the reason of the failure |
|---|---|
| No rollback line was written (its `configure terminal` refused or failed, the session already gone) | "THE ROLLBACK COULD NOT BE SENT (the reason)." |
| Some rollback lines went, then the session failed or gave no prompt | "THE ROLLBACK WAS NOT COMPLETED (the reason): N of M rollback lines were sent." |
| The device refused a rollback line, or a rollback line was not sent | See [When a rollback line is refused](#when-a-rollback-line-is-refused). |
| A rollback line left configuration mode | "THE ROLLBACK WAS NOT COMPLETED (the rollback line `LINE` left configuration mode): N of M rollback lines went in before it." Nothing more is sent: not the lines after it, not `end`, not `configure confirm`. |
| All rollback lines went, then `end` failed | "The rollback lines were sent, but `end` after them failed (the reason)." `rolled_back` is true. |
| All rollback lines went, then the device refused `end` | "The rollback lines were sent, but the device refused `end` after them (the words)." `rolled_back` is true. |
| The device's timer ran out before the rollback started | "No rollback line was sent: the device's own timer of N minute(s) ran out before the rollback started." The device goes back by itself ([the timer](#the-device-timer-revert_after)). |
| The device's timer ran out during the rollback | "THE ROLLBACK WAS NOT COMPLETED: K of M rollback lines were sent before the device's own timer of N minute(s) ran out." |

A line that was sent when the session failed is counted as not sent, since its answer never
came; the record shows it as failed, because the device may have taken it.

## When a rollback line is refused

On IOS, IOS-XE, ASA and NX-OS a refused `rollback` line does not always stop the rollback.
Bogolang reads two things: the indentation of your `rollback` lines, which says where each line
belongs (to the nearest line above it that is less indented), and the prompt the device gives
after each line, which says where the device is. Only the part in brackets counts:
`config-if` in `R1(config-if)#`. The name in front is never compared, so a `hostname` line
changes nothing.

What goes on:

- A refused line with lines indented under it. Those lines are not sent, and the rest goes on.
  A missing interface with its lines under it is the common case.
- A refused line that is the last of its block.
- A refused line that undoes something: it starts with `no` or `default`, in any letter case
  (`no vlan 30`, `no logging host 192.0.2.50`, `default interface GigabitEthernet1/0/2`). Such
  lines never open a place, as far as is known.
- After a refused line or lines not sent, a line at the first level is sent at the top of
  configuration mode. When the device is still in a place, Bogolang sends `exit` first, reads
  the prompt after each one, and stops when it does not reach the top. When that line is an
  `exit` you wrote at the first level and the prompt shows the place of the last first-level
  block, your `exit` is sent in place of Bogolang's. Once a line was refused or skipped, an
  `exit` you wrote at the first level is never sent while the device stands at the top, since it
  would leave configuration mode: it is recorded as not sent, and the rollback goes on with the
  line after it.
- After a refused line that goes on, the next line of the same block is sent only when the prompt
  shows the place of the line it belongs to.

What stops it:

- A refused line followed by a line at its own level, unless it starts with `no` or `default`.
  So most refused lines under an interface (` description old`, ` switchport access vlan 30`)
  stop the rest of the rollback: the next line of the block is at their level.
- A prompt that does not fit what your indentation says: a refused line after which the prompt
  is neither the one before it nor the top; a line the device ran in a place further out than the
  one you wrote it for; an indented line after a refused or skipped line that belongs to an outer
  place; a line after a refused line whose place the prompt does not show; an `exit` that does not
  bring the device to the top.
- A line with no command (empty, or starting with `!`) that is refused or moves the device.
- Lines written at one level in a place the device entered, such as two ` class` lines right
  under a `policy-map` line: Bogolang cannot tell what belongs where, and the first refused line after them stops the rollback.
- An indentation Bogolang cannot read: a tab, a line with no line above it to belong to, or
  uneven indentation (2 spaces, then 1). The whole rollback then runs as before: it stops at its
  first refused line, and the message is "THE ROLLBACK WAS NOT COMPLETED (the device refused the
  rollback line `LINE` (its words)): N of M rollback lines went in before it".

Two rollbacks on IOS:

```text
rollback:
    no logging host 192.0.2.50          <- refused: the host was never added
    logging host 198.51.100.7
    snmp-server location ROOM-2
```

The first line is refused and starts with `no`: the rollback goes on, the two other lines are sent.

```text
rollback:
    logging host 198.51.100.7           <- refused
    snmp-server location ROOM-2
    no logging host 192.0.2.50
```

The first line is refused, does not start with `no` or `default`, and a line at its level
follows: the rollback stops there.

A rollback that goes on, with no timer: the device refuses the second line of

```text
rollback:
    interface GigabitEthernet1/0/2
     switchport trunk allowed vlan remove 30
    no vlan 30
```

That line is the last of its block, so Bogolang sends `exit`, reads `R1(config)#`, then sends
`no vlan 30`. The message:

```text
The change on R1 failed: the verify line `the test` is false. THE ROLLBACK WAS NOT COMPLETED: 2 of 3
rollback lines went in; the device refused 1, `switchport trunk allowed vlan remove 30` (% Invalid
input detected at '^' marker.). No timer was set on the device: check it by hand now.
```

**`rolled_back` is true only when every `rollback` line was taken**, none was skipped and
nothing stopped the rollback. A refused line makes it false, even one that undoes an `apply`
line that never went in: Bogolang cannot pair a `rollback` line with an `apply` line, so the
message names the first refused line for you to judge.

**With `revert_after`, no `configure confirm` follows** a rollback with a refused or skipped
line. The device's own timer then brings back its configuration of before the change, which the
rollback did not fully do.

The messages, after "The change on NAME failed: the reason.":

| How the rollback ended | What the message says |
|---|---|
| It went on to its last line | "THE ROLLBACK WAS NOT COMPLETED: N of M rollback lines went in" and the counts |
| It stopped at a refused line, at an `exit` of Bogolang, or before a line | "THE ROLLBACK WAS NOT COMPLETED (the reason): N of M rollback lines went in" and the counts |
| It stopped at a line the device took | "THE ROLLBACK MAY HAVE GONE INTO THE WRONG PLACE (the reason): N of M rollback lines went in" and the counts |

The counts: "; the device refused 1, `LINE` (its words)", or "; the device refused K, the first
`LINE` (its words)"; then "; 1 was not sent" or "; J were not sent". A count of 0 is left out. Then
comes what became of `end`, then the sentence on the timer. The sentences of the table above (a session
lost, a line that left configuration mode, the timer that ran out) and of a stop (below) gain the same counts.
Their count reads "N of M rollback lines went in", and the counts end that part of the sentence. A line with no command counts as a line.

Each line not sent says why in the run record:

| The line | `error` |
|---|---|
| Under a refused line | `not sent: the line it belongs to was refused` |
| Under a taken line after which the device entered nothing | ``not sent: the device did not enter a place after `LINE` `` |
| In a place the device left when it refused a line | ``not sent: the device left the place of `LINE` `` |
| After a stop | `not sent: the rollback stopped (the reason)` |
| Your first-level `exit` when the device already stands at the top | `not sent: the device already stands at the top of configuration mode` |

An `exit` that Bogolang sends is a row of its own, `[rollback] exit`, whose `said` starts with
`[sent by Bogolang to reach the top of configuration mode]`. It counts in no N, K or J. Your own
`exit` lines are rows like any line.

### What to know when you write a rollback

Bogolang knows where the device is only by its prompt. Each point below follows from that.

1. **Two places with the same prompt cannot be told apart.** Two address families of BGP both
   show `R1(config-router-af)#`. Close each one with `exit-address-family`: Bogolang then sees the
   device go back to `R1(config-router)#` before the next one, and every move is checked.
   Without it, an `address-family ipv4 vrf B` that the device answers with a warning and does not
   enter leaves the device in `vrf A`, and the lines written for `vrf B` go into `vrf A`.
2. **After a refused line, only the same prompt or the top lets the rollback go on.** A refusal
   that moves the device one place up, from `R1(config-router-af)#` to `R1(config-router)#`,
   stops it: the text of a prompt does not say how deep it is.
3. **A line written right after a block, at the level of the block's first line, is sent while
   the device is still in that block**, when nothing was refused before it, as a paste would send
   it. IOS runs a line it does not know there in a place further out and shows that place. A line
   known both in the block and further out runs in the block. This holds at every level:

   ```text
   router bgp 64500
    address-family ipv4 vrf A
     redistribute connected
    neighbor 192.0.2.9 remote-as 64501
   ```

   Here the `neighbor` line is sent while the device is in the place of `vrf A`. Close the block
   first: write `  exit-address-family` after `redistribute connected`.
4. **A first-level line with lines under it, which the block before it runs without opening
   anything**, would take its lines into that block. No such line is known on IOS, IOS-XE, ASA or
   NX-OS. An `exit` at the end of each block removes the case. After a refused line this cannot
   happen: Bogolang first brings the device to the top.
5. **The `exit` you write is accepted** at the end of its block (or a line that starts with
   `exit-`), when the device is one place further out after it. With a line after it in the same
   block, the rollback stops: that line was written for the place you left.
6. **The tries of `exit` count levels of your writing, not places of the device**: at most one
   less than the number of indentation levels of the rollback, and at least one. A device deeper
   than your writing (a line that entered a place with nothing written under it) runs out of tries
   and the rollback stops, which is safe.
7. **`bogo check` warns, in a `rollback`,** about a first-level line that opens a place
   (`interface`, `router`, `vlan` and the like), or a line below it that opens one
   (`address-family`, `class`), with nothing indented under it and a line at its own level after
   it: "the lines after `LINE` stand at its level; if they belong to it, write them under it; if
   `LINE` is refused, this rollback stops there". It also warns about a tab or uneven indentation.
   A line such as ` vrf forwarding A` under an interface opens nothing: write the next line at its
   level, as you would paste it.
8. Every behaviour of a device named here comes from the makers' pages and what is known of the
   IOS parser. A trial on IOS-XE 17.3, NX-OS 6.2 and ASA 9.12 saw the rollback go on inside one
   interface, Bogolang's `exit` and yours reach the top from an interface, and point 5; the rest
   was not seen on a device. See [not-proven.md](not-proven.md).

A replay reads no prompt, so its rollback goes as before.

When the device refuses to open configuration mode, nothing is sent after it: no apply line
and no rollback line. A device with no configuration archive refuses `configure terminal revert
timer N`; a login with no right to configure is refused `configure terminal`. The message is
"The change on NAME failed: the device refused `LINE` (the words of the device). Nothing was
changed: no apply line and no rollback line was sent." `rolled_back` is false. Bogolang knows
that configuration mode is open by the prompt that follows the line: it must be the top of
configuration mode, a name then `(config)#`, as `R1(config)#` (on an ASA in a context,
`fw1/ctx(config)#`). The prompt of a place inside, such as `R1(config-if)#`, counts as a
refusal, with the words "the prompt after it is R1(config-if)#, a place inside configuration
mode, not its top". Another prompt, or none, counts as a refusal too, with the words "the prompt
after it is R1#, not a prompt of configuration mode" or "no prompt came after it". The same check
is made before the rollback lines: none is sent to a device that is not at the top of
configuration mode.

With a timer, an entry refused by its prompt alone (the device printed no refusal mark) may still
have set the device's timer. Then the message is "The change on NAME failed: the device refused
`configure terminal revert timer N` (the words). No apply line and no rollback line was sent. The
device may have set its own timer: it would go back to its configuration of before the change
within N minute(s), which is the same. Check the device now: whether it still stands in
configuration mode, and whether a timer is pending (`show archive config rollback timer`)." An
entry refused by a refusal mark, and `configure terminal` with no timer, keep "Nothing was
changed".

When the line that opens configuration mode fails (a time-out, a session that dies) or the
program is stopped there (Ctrl+C), no apply line went out, so no rollback line is sent either.
The message is "The change on NAME failed: the session failed at `configure terminal` (the
reason). No apply line was sent, so no rollback line was sent." Nothing else is sent after it
either: not `end`, not the cancel key. With a timer it adds that the
device may have set its timer, which would bring back the same configuration. After Ctrl+C the
sentence is written on the error output and the stop goes on. When the line was never written
(the device gave no prompt back after a line cut short, or the stop came while Bogolang looked for
the prompt), the message says "`configure terminal` could not be sent (the reason)". With a timer
the line named is `configure terminal revert timer N`, and the message ends with "No timer was set
by this change."

When the device refuses `end` after the apply lines, or the session fails while `end` is sent,
or the prompt after `end` is still one of configuration mode (it has a part in brackets), the change stops
there. In the last case the words are "the prompt after it is R1(config)#, still in configuration
mode". Then the `verify` lines are not run and the rollback follows. The message is
"The change on NAME failed: the device refused `end` (the words of the device) after all N apply
lines went in. The rollback lines were sent." When the `end` after the rollback lines fails or is
refused (also when the prompt after it shows configuration mode), the message says so, as in the
table above. After a refused `end` the device may still be in configuration mode. When the last
thing Bogolang read on the session was the top prompt of configuration mode, the rollback sends
no `configure terminal` and goes straight to its lines; the record holds `[rollback] configure terminal` as `not sent: the
session already stands at the top of configuration mode`. When the device is still inside a
place, such as an interface, or when Bogolang does not know where it is (after a read that
failed, a line cut short or the cancel key), `configure terminal` is sent and checked as above. A device that
refuses it there gives THE ROLLBACK COULD NOT BE SENT, and you check the device by hand.

When the device refuses `configure confirm` at the end of a change with a timer, the timer
still runs and the device takes the change back by itself. The message is "The change on NAME
was not confirmed: the device refused `configure confirm` (the words of the device). The
device's own timer is set: it goes back to its configuration of before the change within N
minute(s)." The rollback lines are not sent, so `rolled_back` is false. When the session fails
after `configure confirm` was written, Bogolang cannot know whether the device took it: "The
change on NAME was sent, but the session failed at `configure confirm` (the reason). The device
may have taken the confirmation, or it may go back to its configuration of before the change
within N minute(s). Check the device now." After the rollback lines the same case ends with "The
session failed at `configure confirm` (the reason): the device may have taken the confirmation, or
within N minute(s) it loads its configuration of before the change, which is the same state."
When the program is stopped by Ctrl+C after `configure confirm` was
written, Bogolang cannot know whether the device took it. The error output says "The change on
NAME was sent, but the program was stopped at `configure confirm` (KeyboardInterrupt). The device
may have taken the confirmation, or it may go back to its configuration of before the change
within N minute(s). Check the device now." When the stop came before the line was written (while
Bogolang looked for the prompt), it says "`configure confirm` could not be sent (the program was
stopped before it was written, KeyboardInterrupt)", then that the device's own timer is set. In both
cases no rollback line is sent, and the stop goes on. The same holds for the `configure confirm`
after the rollback lines. When Bogolang could not even write
`configure confirm` (a `verify` read was cut short, your test caught the error, and the device then
gave no prompt back), the message is "The change on NAME was not confirmed: `configure confirm`
could not be sent (the reason). The device's own timer is set: it goes back to its configuration
of before the change within N minute(s)." The record shows the line as `not sent`.

`configure confirm` is sent and read as a line of the change: nothing is written before it, and
it waits up to 120 seconds for the prompt after its echo, never for a log message. When
no answer comes in that time, Bogolang cannot know whether the device took it. The message is
"The change on NAME was sent, but `configure confirm` got no answer within 120 seconds. The
device may have taken the confirmation, or it may go back to its configuration of before the
change within N minute(s). Check the device now." No rollback line is sent: if the timer still
runs, the device takes the change back by itself; if the confirmation was taken, the change
stands, and only you can say whether to undo it. `rolled_back` is false. After the rollback
lines, the same time-out ends the message with "`configure confirm` got no answer within 120
seconds: the device's timer may still run. If it does, within N minute(s) it loads its
configuration of before the change, which is the same state."

The confirmation counts as taken only when the device answers it with nothing, log messages
apart, or with an answer known to mean it was taken. A Catalyst 9300 on IOS-XE 17.3 answered
nothing at all. A read of its timer about ten seconds later showed none pending. No answer with words is known yet. Any other words may mean that the timer was not stopped. The message
then quotes them: "The change on NAME was sent, but the device answered `configure confirm` with
words Bogolang does not know (WORDS). The device may have taken the confirmation, or it may go
back to its configuration of before the change within N minute(s). Check the device now." No
rollback line is sent, `rolled_back` is false, and the record shows the line as failed with the
words in `said`. After the rollback lines the message ends "The device answered `configure
confirm` with words Bogolang does not know (WORDS): the device's timer may still run. If it does,
within N minute(s) it loads its configuration of before the change, which is the same state."

A Ctrl+C stops the apply lines and sends the rollback. A second Ctrl+C, half a second or more later, can stop the rollback too. Before the stop goes on, one sentence says how far the rollback got: "The
change on NAME failed: the program was stopped (KeyboardInterrupt). THE ROLLBACK WAS STOPPED (KeyboardInterrupt): N of M rollback lines were sent." It ends with the sentence on the device's timer, or
with "No timer was set on the device: check it by hand now.", then "The apply lines may still be on the device." when an apply line was sent. The line during which the stop came is in the run record as failed, since the device may have taken it; the lines after it are `not sent: the
program was stopped`. Nothing more is written on the session after that stop: not the cancel key, not `end`, and nothing when Bogolang closes the session: only the connection is closed. The lines the
device took stay active. A session your program opened itself stays open, and the device may still be in configuration mode on it. The sentence says so. Close it. If your program goes on with it,
Bogolang first sends the cancel key to find the prompt again. The same holds for any stop during a rollback, also one that a false `verify` line started. A second Ctrl+C that comes before the rollback
has started (while Bogolang sends `end` after the apply lines, or looks for the prompt) cuts it too: no rollback line is sent, and the sentence says "THE ROLLBACK WAS NOT SENT (a second stop,
KeyboardInterrupt, came before it started)", then the sentence on the timer or "check it by hand now". The rollback lines are in the record as `not sent: the program was stopped`. A Ctrl+C while
Bogolang closes the session that a failed change opened does not hide the failure: its sentence is written on the error output first, once, then the stop goes on. Bogolang closes the connection that it opened. N counts the lines the device answered: the one after them may be on the device too.

A stop before the first `apply` line sends no rollback line: nothing was changed. If the device's timer was set, it runs on, and the sentence says until when to change nothing. A stop after an `apply`
line sends the rollback, with or without a `verify` section. Once the rollback has started, or once all lines are in and checked, a stop sends nothing more. If the change was not made whole, one
sentence says what the device may hold. A Ctrl+C in the very first instructions of the end of the block can still pass with no sentence and no rollback. If you pressed Ctrl+C and saw no sentence, check
the device.

In a `for ... parallel` loop Ctrl+C does not stop a change that runs in a turn, and the devices still to come are changed too. Do not make changes in such a loop when you may have to stop it.

When the device refuses an apply line, the message names that line, gives the words of the
device, and says how many apply lines went in before it:

```
The change on core-sw1 failed: the device refused the apply line `switchport trunk allowed vlan add 30` (% Invalid input detected at '^' marker.). 3 of 4 apply lines went in before it. The rollback lines were sent.
```

The rollback is sent, as for a false `verify` line. A refused rollback line may stop it there:
see [When a rollback line is refused](#when-a-rollback-line-is-refused).

When the session fails at an apply line (a time-out, a lost session), Bogolang cannot know
whether the device took that line. The message says so: "The change on NAME failed: the session
failed at the apply line `LINE` (the reason): the device may or may not have taken it. N of M
apply lines went in before it." When the line was never written (the device gave no prompt back
after a line cut short), it says "the apply line `LINE` could not be sent (the reason)" instead.
In both cases the rollback follows, and its sentence comes after.

## What the device answers

On IOS, IOS-XE, ASA and NX-OS each line is sent alone, and Bogolang reads what the device
prints after it: the answer, without the echo of the line, the prompt and the empty lines. A
blank line among the `apply` or `rollback` lines (a template with an empty line) is sent as it
is, like any other line; the device answers it with its prompt. On
Junos each step is read the same way. Each answer is one of three kinds:

| Kind | Bogolang knows | What it does |
|---|---|---|
| Refusal | The device says it did not take the line | Stops the apply lines there, then sends the rollback |
| Warning | The device answered something, and Bogolang does not know what it did with the line | Goes on, prints the answer at once, keeps it in the run record |
| Information | The device answered what every such change gets | Goes on, keeps the answer, prints nothing |

A warning is printed on the error output as:

```
warning: core-sw1 answered to 'switchport access vlan 30': % Access VLAN does not exist. Creating vlan 30
```

A warning does not mean that the line failed, and it does not mean that the line did what you
asked. The same words mean two things on two devices: `% Access VLAN does not exist. Creating
vlan 30` creates the VLAN on a switch, and does not on some routers. So a warning never stops a
change: the `verify` lines are the test of a change. Write them for what the change must do.

Bogolang sorts an answer by short marks at the start of each of its lines, one list for each
platform. Some examples:

| Platform | Refusal | Warning | Information |
|---|---|---|---|
| IOS, IOS-XE | `% Invalid input`, `% Incomplete command`, `% Ambiguous command`, `%ERROR:` | every other answer | `Enter configuration commands, one per line.` |
| ASA | `ERROR:`, `% Invalid input` | `WARNING:`, and every other answer | `INFO:` |
| NX-OS | `% Invalid command`, `Syntax error while parsing`, `ERROR:` | `Warning:`, and every other answer | `Enter configuration commands, one per line.` |
| Junos | `syntax error`, `unknown command`, `missing argument`, `error:` | `warning:` | every other answer |

On every Cisco platform `at '^' marker`, anywhere in a line, is a refusal. So are the marks
version 0.2.0 stopped a change on, anywhere in a line, on IOS, IOS-XE, ASA and NX-OS alike: `%`,
with or without a space, then `Invalid input`, `Invalid command`, `Incomplete command`,
`Ambiguous command`, `Unknown command` or `Unrecognized command`. A mark too many only stops a
change; a mark too few would let it go on after the device said no. The whole list, and
where each mark comes from, is in [not-proven.md](not-proven.md#the-answers-of-a-device-to-a-change).
An answer that fits no mark is a warning: Bogolang does not guess that an unknown text is
harmless, nor that it is fatal. An answer of several lines takes the gravest kind of its lines.

A device also prints its own log messages into a session, such as
`%SYS-5-CONFIG_I: Configured from console by ops on vty0`, at any moment. A line of the form
`%NAME-DIGIT-NAME:`, with or without a time in front, is set apart: it is never a refusal and is
not printed. The time in front may carry the name of the time zone the device was given, after
the clock time, in any case and up to 8 characters (`08:00:01.123 CHAST:`, `08:00:01 Paris:`). A
word alone in front, such as `WARNING:`, is never a zone. The record keeps the log message in
`said`, between square brackets, on the line it came with, a refused line too.

The answer of a line begins at the echo of that line, and ends at a prompt after the echo that is
followed by a quiet of 1 second. A device may draw its prompt again just after a line (a log
message, then the prompt, then more). So when more comes in that second, Bogolang adds it to the
answer and reads on to the next prompt, then waits for a quiet again, all within the 120 seconds
of the line. Before the wait ends, at the end of the quiet or at the end of the 120 seconds,
Bogolang reads once more, so what came in the last moment is read too. After the prompt, empty
rows and log messages may follow, in any order: the line still ends there. The answer, its kind and the prompt checks (`configure terminal`, `end`) go by the
last prompt. This holds for every line of a change on IOS, IOS-XE, ASA and NX-OS, `configure
confirm` and the `verify` reads included; a read gives what follows its echo, without a prompt
drawn again. The device may cut what it prints into pieces: Bogolang judges the whole of what it
read after each piece. Each line of a change costs at least that second. Log messages, a prompt
drawn again and the line drawn again do not make it longer: they are kept, but the quiet counts
from the last other text, or from the first prompt after the echo when that came later. So a port that flaps during a change, with a log message every half
second, does not hold each line for 120 seconds. A piece of a log message, before the rest of it
comes, counts as text and keeps the wait open. Other text that keeps coming holds the line up to
its 120 seconds. There the line ends on its last prompt, or is cut short when no prompt ends what
was read. Text that comes later than the quiet is not
the answer of that line: before the next line it is text before that line (below). After the last
line of the change Bogolang does not read it: a late refusal of `configure confirm` is not seen.
With `logging synchronous`, IOS prints a log message and then draws its prompt again. When
that happens between two lines, the prompt drawn again is not taken for the end of the next
line: Bogolang waits for the echo of the next line, then for the prompt after it. A log message
printed before the echo is kept with the line that follows it. Any other text printed before the
echo is kept too, but for a prompt alone, the line before drawn again, and a piece of the line
itself (with `logging synchronous` the device may echo `descri`, print a log message, then draw
the whole line again; one letter counts as a piece). This holds for every line of a change,
`configure terminal`, `end` and `configure confirm` included. It is printed at once as
`warning: R1 printed before 'LINE': TEXT`, and the record keeps it in `said` of the line that
follows, as `[before the line: TEXT]`. The kind of the line comes from its own answer only.
Nobody can say which line such text answers. But when it holds a refusal mark, a refusal was
printed during the change, and Bogolang does not go on blind: the change stops as for a refused
line at that point. The line just sent keeps its own answer; no apply line follows; `end`, then
the rollback. The message says only what is true: "The change on R1 failed: the device printed a
refusal before the apply line `description new` that cannot be tied to one line (WORDS). 2 of 3
apply lines had been sent when it was seen. The rollback lines were sent." Before `configure
confirm` the confirmation was already sent: when the device took it, its timer is stopped, the
message says so, and the rollback lines follow with no second confirmation. During the rollback
such a refusal stops the rollback, and the message says "THE ROLLBACK MAY NOT HAVE GONE IN", with
how many rollback lines had been sent. Before `configure terminal` it stays a warning: nothing of
the change had been sent yet. The line after the stop is in the record as `not sent: a refusal
was printed before the line before`. Text with a warning mark, or no mark, only warns.
A `verify` read keeps the text printed before its echo the same way: it is printed as the same
warning and kept in `said` of the read's record entry, and it is not part of the output the read
gives. There it never stops anything, refusal mark or not: the `verify` test decides. IOS may also print a log message
just after the echo and then draw the prompt and the line again: that second row is the echo
too, not an answer. A row with other words in front of the line is an answer. If the echo never
comes, the line counts as cut short after 120 seconds, even when log messages keep coming.

When a line is cut short and the device gives no prompt back to the cancel key, nothing more is
written on that session, not even when it is closed: only the connection is closed. A Ctrl+C that
comes while Bogolang looks for the prompt is a stop like any other. During the apply lines it is
the first stop: the rollback follows, and its first line sends the cancel key again to find the
prompt. During the rollback it cuts the rollback, and nothing more is written. A session that is
still unsure where the device stands when it is closed writes nothing either. A device may echo
the cancel key (`^C`) late, just before the echo of the next line. Right after the cancel key such
a row is no text before the line: it is not shown and not kept.

### The run record of a change

Each apply, rollback and confirm line of a change is one line of the run record, with its own
start and its own time. So is the entry with the timer, `configure terminal revert timer N`,
recorded as an `[apply]` line. The plain `configure terminal` and the `end` around the lines are
not recorded when they go well. Each is recorded only when the device answers it with a warning
or a refusal, when text comes before its echo, when the session fails there first, when the
device's timer stops it, or when it is not sent. An answer that is only an information, such as
`Enter configuration commands, one per line.`, leaves them out. The
last column, `said`, holds what the device answered to a line it took, and the log messages
that came with a line:

| The line | `ok` | `error` | `said` |
|---|---|---|---|
| Taken, with no answer | True | empty | empty |
| Taken, with a warning or an information | True | empty | the answer |
| Refused | False | the answer | the log messages, if any |
| Not sent | False | `not sent: ` and the reason | empty |

An answer of several lines is written on one line, its parts joined by ` / `. The CSV file of
`--record-file FILE` always has the column `said`. The table printed on the error output shows it
only when one line at least has something in it.

The record of the refused line above, with its columns of time left out:

| command | ok | error | said |
|---|---|---|---|
| `[apply] vlan 30` | True | | |
| `[apply]  name CAMERAS` | True | | |
| `[apply] interface GigabitEthernet1/0/2` | True | | |
| `[apply]  switchport trunk allowed vlan add 30` | False | `% Invalid input detected at '^' marker.` | |
| `[rollback] interface GigabitEthernet1/0/2` | True | | |
| `[rollback]  switchport trunk allowed vlan remove 30` | True | | |
| `[rollback] no vlan 30` | True | | |

With a fifth apply line after the refused one, the record would show it as `False` with
`not sent: the line before was refused`. A line during which the session failed, or the
program was stopped, is `False` with the reason, and the lines after it are `not sent`. A
`verify` read or the backup read cut by a stop has its line too: `False`, with `KeyboardInterrupt`, or
`not sent: KeyboardInterrupt` when the read was never written. On Junos a `verify` read not sent yet, since Bogolang
still waited for the answer of the read before it, has none. A read outside a change that a stop cuts leaves none.

Under `--replay` and `--dry` no device answers, so no warning comes and `said` stays empty. A
replay still writes one line of the record for each line of the change.

## The result of a change

Write `as NAME` at the end of the header, and NAME holds what became of the change: a `Change`.
This program changes many switches, keeps going when one fails, and prints one line for each:

```bogo
switches: list[Device] = [Device(name="access-sw1", ip=192.0.2.21, platform="iosxe"),
                          Device(name="access-sw2", ip=192.0.2.22, platform="iosxe")]
for sw in switches:
    try:
        change on sw revert_after 5min as c:
            apply:
                vlan 30
                 name CAMERAS
            rollback:
                no vlan 30
            verify:
                not c.warnings
                any(v.vlan_id == "30" and v.vlan_name == "CAMERAS" for v in show("vlan brief").table())
    except ChangeError:
        pass
    except Exception:
        pass
    print(c)
    if c.why:
        print("   ", c.why)
```

Each turn prints one line such as `Change on access-sw1: done, 2 of 2 apply lines went in, 0
warnings`, or `Change on access-sw2: rolled back, 1 of 2 apply lines went in, 0 warnings; rollback
1 of 1 went in`, with the sentence of the error under it when there is one.

The first `except` takes a change that failed: `c` says how far it went. The second takes any other
error of one switch, such as a session that cannot open or a backup that cannot be read: `c` is
then `not made`, with the error's words in `why`, and the loop goes on to the next switch. Ctrl+C
is no error: it ends the whole run. To read `c` after a stop too, read it in a `finally`.

NAME is given before the device is even read, so in a loop it never holds the turn before. While
the `apply` and `rollback` lines are read it is `new`. In a `verify` line it is `applied`, and
`not c.warnings` is a test like any other: a warning on one of your lines takes the change back.
After the block, and in `except ChangeError as e:` around it, where `e.change is c`, it says how
the change ended. A failed change still raises `ChangeError`. After Ctrl+C no `ChangeError` is
raised: read NAME in a `finally`. When the device expression itself fails, NAME is `not made` with
no device, and its `name` is "". A `ChangeError` that comes back from another process keeps its
words, `device` and `rolled_back`; its result stays in that process, and reading `e.change` on it
is an error that says so.

The fields, in the engineer's words:

| Field | What it says |
|---|---|
| `device`, `name` | The device, and its name |
| `state` | How the change ended, below |
| `done`, `dry` | `state` is `done`, or `dry` |
| `rolled_back` | The rollback lines all went in |
| `revert_after` | As given; on Junos 10 minutes when none is given |
| `timer` | What the device's own timer does now, below |
| `stopped` | The name of the first stop (Ctrl+C) that ended the change, or "" |
| `apply_total`, `rollback_total` | How many apply and rollback lines the block gave |
| `rollback_went`, `rollback_refused`, `rollback_not_sent` | What became of the rollback lines |
| `backup` | The file of the configuration read before, or `None` |
| `started`, `lasted` | When the first line went, and how long it all took |
| `why` | The sentence of the error or of the stop, word for word; "" when it went well and no stop came |
| `refused` | The apply line the device refused, one text, or "" |
| `lines` | Every row: each line sent, each read, each `verify` test |
| `applied` | The apply lines the device took |
| `warnings` | Your own lines the device took with a warning |

`refused` is one text, not a list: the apply lines stop at the first one refused. To see every
refused row, of every part, read `[x for x in c.lines if x.state == "refused"]`.

What each `state` means for the device:

| `state` | The device |
|---|---|
| `done` | Holds the change |
| `rolled back` | Holds its configuration of before: every rollback line went in |
| `not rolled back` | The rollback did not all go in: check the device |
| `not made` | Nothing of the change was applied |
| `not confirmed` | Holds the change for now; its own timer takes it back |
| `in doubt` | May have taken the confirmation, or may go back by its timer: check it |
| `new`, `applied`, `dry` | The block is still running, or it was a dry run |

And `timer`: `none`, no timer was set; `runs`, the device goes back by itself when it ends;
`confirmed`, the device took a confirmation; `unsure`, a line that sets or stops the timer was
sent and its outcome is not known. `state` other than `done` does not mean the change was taken
back: read `rolled_back` and `timer`.

Each row of `lines` is a `ChangeLine`: `section` (`open`, `read`, `timer`, `apply`, `verify`,
`confirm`, `rollback`; on Junos also `enter`, `compare`, `check`, `commit` and `leave`), `text`,
`state` (`taken`, `refused`, `not sent`, `failed`; a test is `true`, `false` or `not read`),
`kind`, `answer`, `said`, `why`, `own` (Bogolang wrote it, not you), `prompt`, `start` and
`lasted`. `table(c.lines)` shows them, and `export(c.lines, "rows.csv")` writes them. A `Change`
and a `ChangeLine` are read-only. `table` of a list of `Change` values shows one row for each
change, with its plain fields.

In a dry run NAME is `dry` and every line is a row `not sent`. In a replay the lines are taken
with no answer and no prompt, and the reads give their saved answers.

What to know:

- A `verify` test after a false one is not run and has no row.
- `prompt` is the last prompt read after the line.
- `Change.device` is a `Device`, or `None` when the device expression failed; `name` is always a
  text. `ChangeError.device` is a text.
- The name after `as` cannot be used in the device expression or in the time after
  `revert_after` of the same header, not even as a lambda parameter or a comprehension variable
  there: give the result another name. A lambda parameter with a default, as in `lambda a, c=1:
  a`, is read as a keyword argument and is not refused.
- A program can reach the private names of a `Change`, such as `_lines`; what it changes that way
  is its own doing. Two results are equal only when they are the same one.

## A change under --replay

With `--replay` and without `--dry`, the whole sequence runs on saved outputs and nothing is
sent: the lines only go to the run record, and `verify` reads the saved outputs. The backup
step needs a saved `show running-config` for each device. This tries the `verify` lines
against outputs you wrote by hand. Here the saved `show vlan brief` has no `CAMERAS`, so the
test is false and the rollback is "sent":

```
bogo run --replay saved --record chg.bogo
```

```
ChangeError: The change on sw1 failed: the verify line `any(v.vlan_id == "30" and v.vlan_name == "CAMERAS" for v in show("vlan brief").table())` is false. The rollback lines were sent.
rolled back: True
device  command                start_local                start_utc                  seconds  ok    error
sw1     show running-config    2026-11-20T18:05:22+01:00  2026-11-20T17:05:22+00:00  0.00     True
sw1     [apply] vlan 30        2026-11-20T18:05:22+01:00  2026-11-20T17:05:22+00:00  0.00     True
sw1     [apply]  name CAMERAS  2026-11-20T18:05:22+01:00  2026-11-20T17:05:22+00:00  0.00     True
sw1     show vlan brief        2026-11-20T18:05:22+01:00  2026-11-20T17:05:22+00:00  0.00     True
sw1     [rollback] no vlan 30  2026-11-20T18:05:22+01:00  2026-11-20T17:05:22+00:00  0.00     True
```

Every apply, rollback and confirm line is a line of the run record, marked `[apply]`,
`[rollback]` or `[confirm]`. The plain `configure terminal` and `end` are recorded only as said
in [the run record of a change](#the-run-record-of-a-change).
See [devices.md](devices.md#the-run-record).

## dry_run, confirm and --yes

```
dry_run() -> bool
confirm(question: str) -> bool
```

`dry_run()` is true under `bogo run --dry`, under `bogo test`, and in a packed program
started with `--dry`. A program asks it to say "would add" and not "added", as in the block
above.

`confirm(question)` asks yes or no at the keyboard. `y`, `yes`, `o` and `oui`, in any case,
are yes; anything else is no. With no keyboard the answer is no.
`bogo run --yes`, and `bogo test`, answer yes.

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
if confirm(f"Shut the spare port Gi1/0/48 on {sw.name}?"):
    change on sw:
        apply:
            interface Gi1/0/48
             shutdown
        rollback:
            interface Gi1/0/48
             no shutdown
        verify:
            "administratively down" in show("interfaces Gi1/0/48")
```

## The device timer: revert_after

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
change on sw revert_after 5min:
    apply:
        interface Gi1/0/48
         description spare
    rollback:
        interface Gi1/0/48
         no description
    verify:
        "spare" in show("interfaces Gi1/0/48 description")
```

With `revert_after`, the device itself takes the change back if Bogolang cannot finish, for
example when the session is lost.

**Do not rely on `revert_after` on classic IOS (platform `ios`) for now.** On the one switch tried, a
Catalyst 3560-CX on IOS 15.2(7)E4, a timer that ran out took the change back, but the switch then
kept its configuration locked until someone cleared the lock by hand. The cause is not known. A timer
that was confirmed in time worked. What to look at, and the way out that worked there, are below.

- On IOS and IOS-XE, configuration mode is opened with `configure terminal revert timer N` and
  `configure confirm` is sent after a success, and after a rollback that worked. N is in whole
  minutes, rounded up; less than one minute is refused. The device needs its configuration
  archive set up, or it refuses the timer; nothing has been sent at that point.
- On Junos every change has the timer behind it (below).
- Other platforms refuse `revert_after`.

`--dry` shows the timer lines in their place: the line that opens configuration mode first
under `apply`, and a `confirm` part for the line sent at the end. From the block above:

```
DRY RUN: change on core-sw1. Nothing is sent.
  apply:
    configure terminal revert timer 5
    interface Gi1/0/48
     description spare
  confirm:
    configure confirm
  rollback:
    interface Gi1/0/48
     no description
```

On Junos the dry run always shows the two commit lines, with or without `revert_after`:
`commit confirmed N comment "bogolang <UTC time>"` after the `apply` lines, and `commit` under
`confirm`. A change without a timer on the other platforms prints no `confirm` part.

These two IOS commands were accepted by a Catalyst 9300 on IOS-XE 17.3: confirmed after
success, and the device went back by itself when the program died or the connection was cut
(see Not proven below). That is one release. Check them on the release of your device before
you trust `revert_after` there.

**A timer that ran out on classic IOS.** On the Catalyst 3560-CX on IOS 15.2(7)E4, twelve minutes after
the switch had taken the change back, `show configuration lock` still named an owner, with
`Rollback` as its information, and `show archive config rollback timer` still listed the timer. While
the lock is held, expect that nobody can enter configuration mode (inferred, not tried). If you see this:

1. Compare the running configuration with the backup Bogolang took before the change. There the two
   were the same.
2. Give `clear configuration lock`. The switch names the process that holds the lock and asks for a
   confirmation. Do it only when no rollback is still at work.
3. The timer is still listed. Give `configure confirm`, then check that `show archive config rollback
   timer` answers `%No Rollback Confirmed Change pending`.

This was seen once, on one switch. It is what worked there, not a procedure of the maker.

Each use of the timer makes the device save one file in its configuration archive. Where the
archive keeps a fixed number of files, the oldest one is removed.

**The timer must not win the race**, on IOS and IOS-XE as on Junos (below). The clock starts
when `configure terminal revert timer N` is written. Before each line the change would write after
it (each apply line, each `show` of the `verify` part, `configure confirm`, and each line of the
rollback with its own `configure confirm`), Bogolang reads the time. When less than 30 seconds of
the timer are left, nothing more of the change is written: the device is going back to its
configuration of before the change by itself, and rollback lines sent to it could undo something
that was there before. Only `end` is still sent, to leave configuration mode. The lines not
written are in the run record as `not sent: the device's own timer of N minute(s) ran out`.
`rolled_back` is false. The message says how far the change got:

```
The change on core-sw1 failed: the device's own timer of 5 minute(s) ran out before the change was confirmed, after 2 of 3 apply lines had been sent. The device goes back to its configuration of before the change by itself. No rollback line was sent. Check the device now.
```

When a failure had already started the rollback, the message of the failure is followed by "No
rollback line was sent: the device's own timer of N minute(s) ran out before the rollback
started", or by "THE ROLLBACK WAS NOT COMPLETED: K of M rollback lines were sent before the
device's own timer of N minute(s) ran out". In both cases the device loads its configuration of
before the change by itself, which is the same state. When all the rollback lines were sent and
only their `configure confirm` was left, it is not sent, the message says so, and `rolled_back` is
true.

The time counted is the larger of two clocks: the steady clock of the computer, and its wall
clock. The steady clock may stop while the computer sleeps; the wall clock does not, so a sleep
during a change does not hide time from the guard. A wall clock set forward makes the guard stop
the change early, which is the safe side. When Bogolang had to find the prompt again before a line
(after a line cut short, with the cancel key), it reads the time again before it writes the line.

With `revert_after 1min` only 30 seconds are left for the whole change. Give the timer more time
than the change needs, with room for a slow device: a line can wait up to 120 seconds for its
answer, and nothing is known during that wait, so the check comes before the next line. What the
guard cannot know: it reads nothing of the timer from the device and works from the time alone.
A timer that another session had already started, or a device clock that runs at another pace,
is not seen.

## Time windows

A change can be kept to its hours with `only between`:

```bogo
sw: Device = Device(name="core-sw1", ip=192.0.2.11, platform="iosxe")
only between time"22:00" and time"02:00" UTC:
    change on sw:
        apply:
            ntp server 198.51.100.41
        rollback:
            no ntp server 198.51.100.41
        verify:
            "198.51.100.41" in show("running-config | include ntp")
```

Outside its hours the block does not run and the program stops with an error:

```
BogoWindowError: this block may only run between 22:00 and 02:00 UTC. It is now 17:14 UTC.
```

Under `--dry` it is skipped with the line
`DRY RUN: outside the window 22:00 to 02:00 UTC. The block is skipped.` A window may cross
midnight. The zone is a short name such as `UTC`, written bare, or a full name of the zone
database in quotes, such as `"Europe/Paris"`:
`only between time"22:00" and time"02:00" "Europe/Paris":`. A full name without quotes is not
valid syntax.

## Changes on Junos

Junos does not apply a line when it is typed: lines go into a draft, and `commit` applies the
draft as one piece. The block uses that model:

1. Dry run: print the lines, send nothing. It prints the lines of the change and of the commit
   (`commit confirmed N ...` and `commit`), not the steps around them: `configure`,
   `configure exclusive`, `show | compare`, `commit check` and `exit configuration-mode`.
2. Backup, with `show configuration`.
3. A plain `configure`, then `show | compare`. If the device already holds changes that were not
   committed, they are somebody else's work: the change stops here and leaves them as they are.
   Then `configure exclusive`.
4. The `apply` lines, one at a time. Then `show | compare`, whose answer is printed after the
   line `Junos NAME will change:`. Then `commit check`.
5. `commit confirmed N comment "bogolang <UTC time>"`. N is `revert_after` in whole minutes,
   and **10 when there is no `revert_after`**.
6. The `verify` lines. `show(...)` is sent as `run show ...`.
7. All true: `commit`, which confirms. One false: the `rollback` lines, `show | compare`, then `commit`. Close to the end of the timer no `commit` is sent (below).

```bogo
sw: Device = Device(name="edge-sw2", ip=192.0.2.21, platform="junos")
change on sw revert_after 5min:
    apply:
        set interfaces ge-0/0/5 description spare
    rollback:
        rollback 1
    verify:
        "spare" in show("interfaces ge-0/0/5 descriptions")
```

- **Which lines may be sent.** An `apply` line starts with `set`, `delete`, `activate`,
  `deactivate`, `rename`, `insert`, `copy` or `annotate`, is written with its full path, and
  holds no `|`. A `rollback` line may also be `rollback N`; `rollback 1` returns to the
  configuration before the commit. `rollback 0` is refused: once the change is committed, it is
  the configuration with the change in it. Any other line is refused before anything is sent, in
  a dry run too.
- **A refused line costs nothing.** When the device answers `syntax error`, `unknown command`,
  `missing argument` or `error:`, or the draft fails `commit check`, nothing was applied. The
  draft is emptied (`rollback 0`) and the `rollback` lines are not sent.
- **Bogolang never empties a draft that is not its own.** When the change fails before its first
  `apply` line, as when an answer is lost while it looks for the draft of somebody else, it
  leaves configuration mode and does not send `rollback 0`. The error says that the draft was
  emptied only when the device took `rollback 0`.
- **A refused `rollback` line stops the rollback.** The lines before it may already be in the
  draft, so the draft is emptied and nothing is committed: "THE ROLLBACK WAS NOT COMMITTED (the
  device refused the rollback line `LINE`): Bogolang emptied the draft and committed nothing.
  The device's own timer of N minute(s) takes the change back by itself. The change may still be
  active until then: commit nothing on this device until 14:32:10 UTC+01:00. Check the device."
  The timer of `commit confirmed` brings back the configuration of before the change.
- **The timer must not win the race.** The time counts from the sending of `commit confirmed`,
  so the commit itself is in it. When less than 30 seconds of the N minutes are left, or none,
  the change is not confirmed, and after a false `verify` line no rollback is committed. The
  device takes the change back by itself. The error says what was sent: "NO ROLLBACK LINE WAS
  SENT", or "THE ROLLBACK LINES WERE LOADED AND NOT COMMITTED" when the time ran out while they
  went out. `rolled_back` is false. The clock is read before the confirming `commit`, before
  the first `rollback` line and before their `commit`. The time is the larger of two clocks, as
  on IOS. Give a `revert_after` well above the time a commit takes on the device.
- When the answer to the confirming `commit` comes after the N minutes, the device may have
  gone back first. The error says "The change on NAME may be confirmed", and the state is `in
  doubt`.
- When the answer to the confirming `commit` is empty or not known, it is the same: "The change on
  NAME may be confirmed: the answer was not clear while the confirming `commit` was sent
  (ANSWER)", the state is `in doubt` and `timer` is `unsure`. An answer that holds a refusal gives
  "The change on NAME could not be confirmed".
- **A rollback that changes nothing is not committed.** After the last `rollback` line Bogolang
  sends `show | compare`; the run record has its line `[compare]`. When the device shows no
  difference, the `commit` could keep the change. So it is not sent, the change is an error
  with `rolled_back` false, and the device's timer takes the change back.
- After a read in `verify` that got no answer, Bogolang first reads that answer, for up to 30
  seconds. When it does not come, nothing more is committed and the device's timer takes the
  change back.
- **After an error that says that the device takes the change back by itself, commit nothing on
  that device before the time the error gives.** Any commit on the device keeps the change that
  failed, also one that changes nothing. The time is the N minutes and two minutes more, by the
  clock of this computer: a device can go back some seconds late. It counts from the moment the
  failed change left the device, so a long `verify` makes the wait longer. Bogolang refuses a new
  `change` block of the same program on the same device until then: "an earlier change of this
  program on this device is not confirmed". It says how long to wait. It cannot see another
  program, another engineer, the command line, or the same device by another address.
- A lost session: the device's timer does the rollback.
- A session lost while `commit confirmed` is being sent, before its answer is read, gives a
  `ChangeError` with `rolled_back` false: "The change on NAME is not confirmed: the session
  failed while the commit was sent (WHY). The device may have made the commit. If it did, its own
  timer of N minute(s) takes the change back by itself. The change may still be active until then:
  commit nothing on this device until 14:32:10 UTC+01:00. Check the device." A stop from outside
  at that moment (Ctrl+C) writes the same sentence on the error output and goes on as a stop. The
  `[commit]` line of the run record is marked as failed. An answer that holds a refusal and no
  `commit complete` is not this case: the error says that the device did not complete the commit
  and that nothing was applied. An answer with neither of the two, or one that also says that the
  commit will be rolled back automatically, is this case, with "the answer was not clear".
- A session lost, or a stop, while a `commit` is sent may have made it. At the confirming
  `commit`: "The change on NAME may be confirmed: the session failed while the confirming
  `commit` was sent (WHY). The device may have made the commit. If it did not, its own timer of N
  minute(s) takes the change back by itself: commit nothing on this device until 14:32:10
  UTC+01:00. Check the device." After Ctrl+C the error output says "The change on
  NAME was sent, but the program was stopped at the confirming `commit` (KeyboardInterrupt)",
  then the same. At the rollback's `commit`: "THE ROLLBACK MAY NOT HAVE GONE IN (the session
  failed while its `commit` was sent (WHY)). The device may have made that commit. If it did not,
  its own timer of N minute(s) takes the change back by itself: commit nothing on this device
  until 14:32:10 UTC+01:00. Check the device now." A stop at a rollback
  line, before its `commit`, says "THE ROLLBACK WAS STOPPED (KeyboardInterrupt) before its commit:
  Bogolang empties the draft and commits nothing", then the sentence on the timer. After each of
  these stops Bogolang empties the draft and leaves configuration mode, as it always did.
- A stop while Bogolang leaves configuration mode on Junos prints what the change had reached,
  then the stop goes on. The sentence of that ending is written once on the error output, with
  " The program was stopped (KeyboardInterrupt) while Bogolang left configuration mode." after it.
  When the stop comes while `rollback 0` is sent, the sentence does not say that the draft was
  emptied. It says that the device frees the draft and the lock when it ends the session.
  After a change made and confirmed nothing is printed.
- A stop that comes while Bogolang ends the change on Junos sends no configuration line and no
  `commit` after it. One sentence on the error output says what the device may hold, and `why` of
  the result holds it. When the device may hold the change, the state is `in doubt` and the
  sentence gives the time until which to commit nothing. A stop in a few instructions of the
  program can still miss the sentence.
- `commit synchronize` is not sent: on a device with two routing engines, the commit is not
  copied to the second one unless the device is set to do so.
- The run record marks each line: `[enter]`, `[apply]`, `[compare]`, `[check]`, `[commit]`,
  `[verify]`, `[confirm]`, `[rollback]`, `[leave]`.

Tried on a virtual Junos switch (26.2R1.7): a dry run, a change that succeeds with
`revert_after 2min`, a false `verify` line, a line the switch refuses, and a draft left by
another login. Tried again with version 0.1.1, on the same release, on a port with no
configuration: `revert_after 2min` with add, verify and remove (`commit confirmed 2`, the
`verify` read, `commit`, twice; the port as before); a false `verify` line (the rollback lines,
then `commit`; `rolled_back` true); a line the switch refuses ("Nothing was applied: the draft
was emptied"; `rolled_back` false). Tried again with version 0.4.0: these three cases, a rollback that
changes nothing (no `commit`; the switch went back by its timer), and a new change refused while
that one waited. The 30 second guard, a lost session and Ctrl+C were tried
in the tests only. Junos on real hardware was not tried.

## Changes over NETCONF

On Junos the target of a change can also be a session open with `netconf(...)`
([its page](apis-platforms.md#netconf)). New in 0.4.0. The lines of the device are the same, so a
program moves from SSH to NETCONF by its header and its `verify` lines:

```bogo
sw: Device = Device(name="edge-sw2", ip=ip"2001:db8::21", platform="junos")
port: str = "configuration/interfaces/interface[name=ge-0/0/5]"
with netconf(sw, timeout=2min) as nc:
    change on nc revert_after 5min:
        apply:
            set interfaces ge-0/0/5 description spare
        rollback:
            rollback 1
        verify:
            nc.get_config(port).value("description") == "spare"
```

`as NAME` gives [the result](#the-result-of-a-change), as over SSH. With an IPv4 address nothing else
changes. Take SSH for the usual case, and when `verify` needs
`show`. Take NETCONF for a device that opens port 830 only, or for errors that the device gives as
data.

In order: the running configuration is read and kept in `backups`, as an `.xml` file; the draft of
the device is locked; the `apply` lines are loaded, one request for each; what will change is
printed; the draft is checked; a commit goes out with the device's timer behind it, 10 minutes when
there is no `revert_after`; the `verify` lines run; a second commit confirms; the lock is given back.
The rules of [Changes on Junos](#changes-on-junos) on the timer, on `rollback 0`, on a rollback that
changes nothing and on the time to wait after a failed change are the same here.

What is not the same:

- **Junos only.** Another platform is refused, `iosxe` too. The device must offer a draft, a confirmed
  commit and a check, or the change is refused before anything is sent.
- **A line starts with `set`, `delete`, `activate`, `deactivate`, `copy` or `rename`**, or is
  `rollback N` under `rollback`, with N from 1 to 49. `insert` and `annotate` work over SSH only: the
  one switch that was tried refused them. So a new term of a filter goes to the end of its list and
  cannot be moved. A line holds no control character, a tab among them, and a `delete` line names
  what it deletes.
- **There is no `show(...)` in `verify`.** Read with `nc.get_config(...)`, or by another way: a `ping`
  or a read by `ssh(sw)` says more than the configuration does.
- **Somebody else's draft or lock** makes the device refuse the lock. The change ends there, and
  nothing of theirs is touched.
- **A change that changes nothing sends no commit.** When the device shows no difference, the
  `verify` lines still run. All true: `state` is `done`, `timer` is `none`, and one line on the error
  output says that no commit was made. A change that only moves things in a list may show no
  difference: make it over SSH.
- **After an ending that leaves the change to the device's timer, the session is closed**, so that
  nothing more sent on it can confirm the change. The next use of it is an error. That does not
  bring the old configuration back sooner.
- The time to wait after such an ending is one for both ways: a failed change over NETCONF also stops a
  new one over SSH, and the other way round. The old configuration is back when `show system
  commit` has a new first line with no `rollback pending` under it, and the lines of the change are
  gone.
- **Ctrl+C** before the first commit empties the draft and gives the lock back. After it, the
  `rollback` lines are sent. During a request the connection is closed at once and nothing more is
  sent; the sentence on the error output says what the device may hold.
- **In a `for ... parallel` loop Ctrl+C does not stop the turns.** The devices still to come are changed
  too. Do not make changes in such a loop when you may have to stop it.
- `timeout` is the limit of each request, but a commit has 2 minutes at least. With a longer
  `timeout`, a commit with no answer is waited for that long, and the time to wait counts from then.
- A session made in the header, `change on netconf(sw):`, stays open until the program ends when the
  change goes well. Write `with netconf(sw) as nc:`.
- No comment goes with the commit. A device that asks for one refuses it, and the change is not made.
- The backup can hold password hashes. It is a record to read, not a file to load as it is. A
  configuration larger than 64 MiB cannot be kept, so such a device cannot be changed this way.
- `--dry` sends no line of the change, but `netconf(sw)` around it opens its session: add `--replay`
  to contact nothing. A replay needs the saved `hello.txt` and `get_config_all_da39a3ee.xml`. Give
  `verify` a path: `get_config()` with none is saved in the same file as the backup read.

Two things hold for both ways. A commit of yours can confirm the change of somebody else that still
waits on its timer: Bogolang does not look for one. And a rollback can put the members of a list, the
VLANs of a trunk for example, in another order, with the same meaning.

Tried on 26 December 2026 on one virtual Junos switch (26.2R1.7), over IPv4, each case once: a change that
succeeds and its removal, a false `verify` line, a refused line, and a refused `rollback` line, after
which the switch went back by itself. No change was made on a device at an IPv6 address, over SSH or
over NETCONF. The rest is in [not-proven.md](not-proven.md#changes).

## Platforms

A change block works on `ios`, `iosxe`, `asa`, `nxos` and `junos`. Other platforms are refused
before anything is sent. See [devices.md](devices.md#what-works-on-which-platform).

## Not proven

Tried on real equipment, with version 0.1.1, on a Catalyst 9300 with IOS-XE 17.3: a
description on a port that is not connected, nothing saved to the startup configuration, and
the port read again from a new session after each case.

| Case | What happened |
|---|---|
| Add, verify, remove | Both changes went in; both `verify` lines were true |
| A `verify` line false on purpose | The rollback lines were sent; `ChangeError`, `rolled_back` true |
| A line the device refuses | The device answered `% Invalid input`; the rollback lines were sent |
| `revert_after 5min`, confirmed | The device saved its configuration, set the timer, then logged the confirm |
| `revert_after 2min`, the program dies after the apply lines | Nothing was confirmed; the device warned after one minute and went back by itself after two |
| `revert_after 2min`, the connection cut while the program runs | Bogolang said the verify line could not be read, THE ROLLBACK COULD NOT BE SENT, and the timer was set; `rolled_back` false. The device went back by itself |

Before that, one change on an IOS-XE 03.06 switch.

On an ASA 9.12, on a port that was shut down and held no name, no address and no description,
with no timer (an ASA has none, and `revert_after` is refused there before anything is sent):

| Case | What happened |
|---|---|
| Add, verify, remove | Both changes went in; the port as before |
| A `verify` line false on purpose | The rollback lines were sent; `rolled_back` true |
| A line the firewall refuses | `% Invalid input`; the rollback lines were sent |

The log of the firewall showed the apply and rollback lines and nothing else in configuration
mode.

On a Fibre Channel switch on NX-OS 6.2, on a Fibre Channel port that was shut down, with no
description and no server logged in to it, with no timer:

| Case | What happened |
|---|---|
| Add, verify, remove | Both changes went in; the port as before |
| A `verify` line false on purpose | The rollback lines were sent; `rolled_back` true |
| A line the switch refuses | `% Invalid command`; the rollback lines were sent |

With version 0.3.0, which sends the lines one at a time, on the same Catalyst release (IOS-XE
17.3) and on a Fibre Channel switch on NX-OS 6.2, a description on an unused port that was down:
add, verify and remove; a line the device refuses (`% Invalid input detected at '^' marker.` and
`% Invalid command at '^' marker.`; the rollback lines were sent, `rolled_back` true); a false
`verify` line (the rollback lines were sent). On the Catalyst also `revert_after 5min`: the
device answered the timer entry with two lines sorted as information, answered `configure
confirm` with nothing, and showed no timer pending afterwards. No log message and no text before
a line came during these changes. With version 0.3.0 on the ASA 9.12: add, verify and remove (the
firewall answered nothing on any configuration line); a line the firewall refuses (`ERROR: %
Invalid input detected at '^' marker.`, no line sent after it, the rollback lines were sent); a
false `verify` line (the rollback lines were sent). Each read there took about 1.1 seconds and gave
the full answer. On 2 December 2026, on the same three devices, the rollback that goes on past a
refused line, each time after a false `verify` line: a refused `no` line under the port and its
sibling sent; a port that does not exist refused, the line under it not sent, the rest sent; a
refused last line of a block, then Bogolang's `exit` and the next block; your own `exit` closing a
block. On the Catalyst also a refused first-level line with `revert_after 5min`: the rollback
stopped, no `configure confirm` was sent and the device went back by itself. Each ended as this
page says ([not-proven.md](not-proven.md)).

With version 0.4.0, on one Catalyst 3560-CX with classic IOS 15.2(7)E4 (platform `ios`): a
description on a port with an empty configuration and nothing connected, then a test VLAN, and
nothing saved to the startup configuration. There was no timer but in the last two cases:

| Case | What happened |
|---|---|
| Add, verify, remove | Both changes went in; both `verify` lines were true; the port as before |
| A `verify` line false on purpose | The rollback lines were sent; `ChangeError`, `rolled_back` true; the port as before |
| A line the switch refuses | `% Invalid input detected at '^' marker.`; the rollback lines were sent; `ChangeError`, `rolled_back` true; the port as before |
| Ctrl+C after the apply lines, sent by a program while a `verify` line waits | The rollback lines were sent and one sentence said so; the program ended with code 130; the port as before |
| The connection cut from the PC after the apply lines | Bogolang said the verify line could not be read, THE ROLLBACK COULD NOT BE SENT, and no timer was set; `rolled_back` false. The description stayed until a second change on a new session removed it |
| A test VLAN made and allowed on the unused port, then taken away, in four changes | Each `verify` line was true; the port and the VLAN table as before |
| The same VLAN, a `verify` line false on purpose | The rollback lines were sent, `no vlan` among them; `ChangeError`, `rolled_back` true; the VLAN gone, the port and the VLAN table as before |
| `revert_after 5min`, confirmed, twice | The switch saved its configuration, set the timer and took `configure confirm`; the port as before |
| `revert_after 2min`, the program dies after the apply lines | Nothing was confirmed; the switch warned one minute before and took the change back on time, **but kept its configuration locked** until the lock was cleared by hand ([the timer](#the-device-timer-revert_after)) |

Not tried on real equipment: other releases, a change on an Ethernet switch on NX-OS, Ctrl+C
during a change on another platform than classic IOS, and a Junos change on real hardware. See [not-proven.md](not-proven.md).

The rules of the block stop accidents. They are not a security wall: a program can still reach
a device with a Python package and change it outside a `change` block. The real limit is what
the device account may do.
