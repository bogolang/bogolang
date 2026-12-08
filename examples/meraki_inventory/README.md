# meraki_inventory

This program reads the networks and the devices of one Meraki organisation
through the Dashboard API. It prints the devices as a table, counts them by
model, and lists the devices that do not run the firmware you want for their
product family. Every request is a read.

Run it from this folder, on the saved answers in `saved`:

```
bogo run --replay saved meraki_inventory.bogo
bogo test meraki_inventory.bogo
```

With `--replay saved` nothing is contacted and no API key is needed. The saved
answers were written by hand. The organisation, the names, the serial numbers
and the addresses are invented.

To use it on your own organisation:

1. Store your API key once: `bogo login --api meraki`.
2. Set `org` to the name or the number of your organisation, and `wanted` to
   your own firmware baseline.
3. Run it without `--replay`. It then really connects to the Meraki cloud.
   Add `--save-replay saved` to keep the answers for a later replay.
