<p align="center"><img src="bogolang/data/icon-256.png" width="96" alt="The Bogolang icon"></p>

<h1 align="center">Bogolang</h1>

<p align="center"><b>A programming language for network and telecommunications engineers, built on Python.</b></p>

<p align="center">
  <a href="https://bogolang.org">Website</a> ·
  <a href="https://bogolang.org/downloads/">Downloads</a> ·
  <a href="https://bogolang.org/docs/">Documentation</a> ·
  <a href="https://bogolang.org/examples/">Examples</a> ·
  <a href="https://bogolang.org/docs/roadmap/">Roadmap</a> ·
  <a href="https://bogolang.org/fr/">Français</a>
</p>

<p align="center">
  <a href="https://bogolang.org/downloads/"><img src="https://img.shields.io/badge/version-0.4.0-1F3864" alt="Version 0.4.0"></a>
  <img src="https://img.shields.io/badge/Windows%20%7C%20Linux-64--bit%20x86-1F3864" alt="Windows and Linux, 64-bit x86">
  <img src="https://img.shields.io/badge/built%20on-Python%203.15-1F3864" alt="Built on Python 3.15">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-FFC247" alt="MIT licence"></a>
</p>

Bogolang is a language of its own: a `.bogo` file is not Python. It has its own literals,
its own statements, its own rules and its own tools, and one page defines it, the
[language reference](docs/language-reference.md). It is built on Python 3.15: a program runs
on the Python engine that Bogolang carries, and every Python package keeps working.

Addresses, subnets, interfaces and units are real types. Reaching hosts, reading devices, testing an
access list or planning a radio link are built-in commands. A change to a device
is refused when it has no rollback.

Version 0.4.0 is an early version, for trial.

## One program

```
edition 2027
"""Is everything up?"""


class Morning:
    hosts: list[IP] = [192.0.2.1, 192.0.2.10, 198.51.100.7]
    slow: Duration = 50ms

    @staticmethod
    def main(args: list[str]) -> None:
        for r in ping_all(Morning.hosts, count=3, timeout=1s):
            if not r.ok:
                print(f"{r.host}: DOWN")
            elif r.avg is not None and r.avg > Morning.slow:
                print(f"{r.host}: slow, {r.avg} with {r.loss} loss")
            else:
                print(f"{r.host}: ok")
```

Saved as `morning.bogo`, it runs with `bogo morning.bogo`. There is no compilation.
The file is checked, then run, each time.

- `192.0.2.1`, `50ms` and `1s` are values with a type. `r.avg > Morning.slow` compares
  two durations. Comparing a duration with a rate is a mistake.
- The check runs before the program starts. A mistake in a type stops it there, with
  the line, the column and what to write.
- A program is a class, and it starts in `main`, as in Java.

## What it does

| For | Bogolang gives |
|---|---|
| Reach | Its own `ping`, `ping_all`, `trace`, `tcping`, `scan`, with size, "do not fragment" and DSCP |
| Devices | Inventories, read-only SSH sessions, show commands as tables, SNMP, backups, snapshots before and after a work |
| Changes | The `change` block: apply, rollback, verify. `--dry` shows what would be sent and sends nothing |
| Configurations | The configuration as an object, audit rules, differences, templates |
| Planning | Free subnets, overlaps, route lookup, an access-list test that never guesses |
| Telecom | Radio link budgets, rain, fibre loss, Erlang, voice quality, optical readings |
| Topology | From CDP and LLDP: a drawing, a text to read and keep, and a comparison with your plan |
| Output | Tables, Excel, charts, Word and HTML reports, mail and mail drafts |
| Watching | `watch`, `alert when`, and listeners for syslog, SNMP traps, NetFlow and sFlow |
| Other systems | Web APIs, Meraki, RESTCONF, NETCONF, the serial console |
| Trying safely | `--replay` runs a program on saved answers and connects to nothing |

Device sessions are read-only unless a `change` block says otherwise. Logins are kept in
the protected store of the system, never in a file.

## Cisco devices

Bogolang opens read-only sessions to Cisco devices on IOS, IOS-XE, ASA, NX-OS and AireOS. The
`change` block is for the first four; AireOS is only read. Bogolang also reads a Meraki
organisation through its Dashboard API.

Not all of this was tried on real devices. NX-OS was tried on one Fibre Channel switch only,
never on an Ethernet switch. A change was tried on IOS, IOS-XE, ASA and NX-OS. On IOS it was a
port description and a test VLAN, on one switch of one release.
[docs/not-proven.md](docs/not-proven.md) gives the models, the releases and the limits.

Three use cases, each with an example that runs on saved answers, with no device:

- Add a VLAN to switches, with a rollback and a check: [change_vlan](examples/change_vlan)
- List the devices of a Meraki organisation and their firmware:
  [meraki_inventory](examples/meraki_inventory)
- Compare devices before and after a maintenance: [snapshot_compare](examples/snapshot_compare)

## Install

Bogolang has an installer for Windows and one for Linux (64-bit x86). Each carries its
own Python 3.15 engine and everything else it needs. It does not use a Python the PC
already has, and does not disturb it. No administrator right is needed, but on Linux the
installer may ask once for the administrator password, for one optional setting of ping.

See [docs/install.md](docs/install.md).

## Read more

- [docs/language-reference.md](docs/language-reference.md): the definition of the language,
  in numbered rules. The folder [conformance](conformance) holds the programs that test them.
- [docs](docs/README.md): the pages, from a first program to the reference of every
  built-in name. In a terminal, `bogo doc NAME` prints one entry.
- [docs/vscode.md](docs/vscode.md): the extension for VS Code. It shows the mistakes while
  you write.
- [examples](examples): fourteen programs. The nine that would use the network carry saved
  answers; the other five contact nothing. So each one runs on any PC with no device and no
  network.
- [docs/not-proven.md](docs/not-proven.md): what was tried on real equipment and what was
  not, said plainly.
- [docs/decisions.md](docs/decisions.md) and [DESIGN.md](DESIGN.md): how Bogolang was
  decided and built, step by step.

## Report a problem or contribute

Problems and proposals go to the [issue tracker](https://github.com/bogolang/bogolang/issues).
[CONTRIBUTING.md](CONTRIBUTING.md) says what to put in a report, how to propose a change and
which checks to run. Report a security problem by mail, not in an issue: see
[SECURITY.md](SECURITY.md). Everyone who takes part follows the
[code of conduct](CODE_OF_CONDUCT.md).

## Licence

MIT. The installers also carry other free software, each under its own licence; the
folder `LICENSES` of an installation lists them.
