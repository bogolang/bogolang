# acl_test

Reads the saved configuration `edge-rt1.cfg` and asks its access list `OUTSIDE-IN` whether
some flows would pass. Each answer comes with the line that decided it. The test never
guesses: two flows meet a line it cannot judge for sure (`established`, and an ICMP kind),
and the table says so and names that line. No device is contacted.

```
bogo run acl_test.bogo
bogo test acl_test.bogo
```

To use it on your own network:

- Put a saved configuration of your router in the folder and its name in `config_file`.
- Put the name or number of the access list in `list_name`.
- Write your own flows in `flows`. A port of 0 means the flow has none, as for ICMP.
- The program reads the file as `iosxe`. For another platform, change the word `platform=` in
  `main`. Lists of IOS, IOS-XE, ASA and NX-OS and filters of Junos are read
  ([the forms and the limits](../../docs/planning-routes-acl.md)).
