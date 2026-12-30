# change_vlan

Adds VLAN 30 to each switch in `devices.csv` and allows it on the uplink trunk named in the
`trunk` column. It reads `show vlan brief` first and leaves alone a switch that has the VLAN
already. The change is a `change` block: its `rollback` lines are sent if a `verify` line is
false, if the device refuses a line, or if the program is stopped after an `apply` line was
sent. When it is stopped, the
sentence that says whether the rollback went in is written on the error output, and the stop
goes on. A change block with no rollback is refused before the program runs.

The two `verify` lines are exact. The first reads the table of `show vlan brief`: the number and
the name must both be those of the VLAN, so 300 does not pass for 30. The second reads the list
of allowed VLANs of the trunk, with its ranges, also when it goes on over several lines: 30 is in
`20-40`, and it is not in `130,301`.

Run it with `--dry`: each change is printed and nothing is sent. `--replay saved` answers the
read-only `show vlan brief` from the saved outputs, so no device is contacted at all.

```
bogo run --dry --replay saved change_vlan.bogo
bogo test change_vlan.bogo
```

To use it on your own network:

- Put your switches in `devices.csv`, with the uplink of each in the `trunk` column. A device
  with the role `router` is skipped.
- Set `vid` and `name` at the top of the class. Write the name in one word: the table of
  `show vlan brief` cuts a name at its first space, so the check would be false.
- Store a login once with `bogo login default`.
- Run it with `--dry` and without `--replay` first: it then really reads each switch, and
  prints the change without sending it.
- Without `--dry` and without `--replay` the change is really sent. Before each change
  Bogolang takes a backup of the running configuration.
- Check the lines against the software release of your switches before a real run.
