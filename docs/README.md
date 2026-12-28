# Bogolang documentation

These pages describe Bogolang 0.4.0, a language for network and telecom engineers built on
Python 3.15. Start with [install.md](install.md) and [first-program.md](first-program.md).

## The pages

| Page | What it holds |
|---|---|
| [install.md](install.md) | Windows and Linux installers, a PC with no internet, other engines, removal |
| [first-program.md](first-program.md) | From `bogo new` to a run, a check, a test and a run on saved answers |
| [language.md](language.md) | The class rule, types on every line, what differs from Python, the new statements, editions |
| [types-and-units.md](types-and-units.md) | Addresses, subnets, interfaces, VLANs and the units, with what may be added to what |
| [reach.md](reach.md) | `ping`, `ping_all`, `trace`, `tcping`, `resolve`, `scan` |
| [devices.md](devices.md) | Inventories, read-only sessions, logins, SNMP, backups and snapshots |
| [changes.md](changes.md) | The `change` block: apply, rollback, verify, `--dry`; on Junos over SSH or NETCONF |
| [config-audit-templates.md](config-audit-templates.md) | The configuration as an object, audit rules, templates |
| [planning-routes-acl.md](planning-routes-acl.md) | Address planning, route lookup, the access-list test |
| [logs-topology.md](logs-topology.md) | Log events, and the topology from neighbours: its drawing, its text, its comparison |
| [telecom-optics.md](telecom-optics.md) | Radio and fibre budgets, rain, traffic, voice, optics |
| [output-reports-mail.md](output-reports-mail.md) | Tables, Excel files, charts, reports, mail and mail drafts |
| [apis-platforms.md](apis-platforms.md) | Web APIs, Meraki, RESTCONF, NETCONF, the serial console, the table of platforms |
| [watch-listen.md](watch-listen.md) | `watch`, `alert when`, and the listeners for syslog, traps, NetFlow and sFlow |
| [tools.md](tools.md) | Every `bogo` command, and `--replay`, `--dry`, `--record` |
| [vscode.md](vscode.md) | The extension for VS Code, and the two commands any editor can use |
| [editors.md](editors.md) | The language server `bogo lsp` in other editors: Neovim, Emacs, the limits, what to do when nothing happens |
| [check-an-installation.md](check-an-installation.md) | A list to follow on a clean PC: what to do and what to see |
| [releasing.md](releasing.md) | For the owner of the project: how a version is built and published |
| [language-reference.md](language-reference.md) | The definition of the language, in numbered rules: literals, statements, structure, types, editions |
| [reference.md](reference.md) | Every built-in name with its signature and its text, made from the code |
| [not-proven.md](not-proven.md) | What was tried on real equipment and what was not, said plainly |
| [roadmap.md](roadmap.md) | What 0.1.1, 0.1.2, 0.2.0, 0.3.0 and 0.4.0 changed, and what is planned after them, in which version |
| [decisions.md](decisions.md) | The history: the plan, the decisions and the open points, as they were written |

In the terminal, `bogo doc NAME` prints the entry of one built-in name.

## The examples

The folder [../examples](../examples) holds fourteen programs, one for each kind of work.
Each has a short README, a `Test` class, and, when it would open a session or send a probe,
its saved answers in a folder `saved`. So each one runs on any PC with no device and no
network:

```
bogo run --replay saved reach_hosts.bogo
bogo test reach_hosts.bogo
```

| Example | What it does |
|---|---|
| [reach_hosts](../examples/reach_hosts) | Pings four hosts at once with `ping_all`, traces the path to one and scans a small network |
| [device_table](../examples/device_table) | Reads `show version` from each device of an inventory, four at a time, and prints model, version and uptime |
| [backup_diff](../examples/backup_diff) | Takes a fresh backup of each device and shows what changed since the earlier one, section by section |
| [change_vlan](../examples/change_vlan) | Adds a VLAN and allows it on the uplink trunk, in a `change` block with its rollback; run with `--dry` |
| [audit_rules](../examples/audit_rules) | Checks five house rules against saved configurations and prints the checks that failed |
| [address_plan](../examples/address_plan) | Gives each new site the next free subnet and a link to the hub, then prints the space still free |
| [acl_test](../examples/acl_test) | Asks an access list whether flows would pass, with the line that decided; it never guesses |
| [snapshot_compare](../examples/snapshot_compare) | Takes snapshots before a maintenance and shows what moved after it |
| [dual_stack](../examples/dual_stack) | Looks up an IPv4 and an IPv6 address on an IOS-XE router and a Junos switch, then names the IPv6 routes the router lost since a snapshot |
| [radio_link](../examples/radio_link) | Plans a microwave hop: free-space loss, Fresnel zone, fade margin, rain and availability |
| [report_chart](../examples/report_chart) | Turns a day of uplink readings into a table, an Excel file, a chart and an HTML report |
| [meraki_inventory](../examples/meraki_inventory) | Reads the networks and devices of a Meraki organisation and lists firmware that is not the one wanted |
| [watch_alert](../examples/watch_alert) | Watches the loss to two hosts, then raises and clears an alert with `alert when` |
| [syslog_listener](../examples/syslog_listener) | Listens for syslog from two devices with `on syslog`, counts the events and prints the serious ones |
